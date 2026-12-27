"""The WARA-PS officer: runs single tasks (level 2) and TSTs (level 3) on the action servers.

A task is refused while its action server is busy with another one. In a TST,
a ``seq`` starts its next child when the current one finishes, and a ``conc``
starts all its children together.
"""

import json
from collections.abc import Callable

from smarc_action_base.gentler_action_client import ClientReport, GentlerActionClient
from smarc_action_base.smarc_action_base import SMARCActionClient

from waraps_officer.commands import (
    Leaf,
    Mission,
    Ping,
    QueryTask,
    Rejection,
    SignalTask,
    SignalUnit,
    StartTask,
    leaves,
    parse_exec_command,
    parse_json_object,
    parse_tst,
)
from waraps_officer.health import health_is_ready, health_label, officer_health
from waraps_officer.mission_run import (
    ActiveMission, MissionRun, NextSteps, Phase, next_after_leaf, start_run,
)
from waraps_officer.replies import (
    DirectExecutionInfo,
    ExecReply,
    ExecutingRow,
    Feedback,
    TaskReply,
    TaskResponse,
    TstExecutionInfo,
    TstRow,
    direct_execution_info,
    executing_tasks,
    to_feedback_status,
)
from waraps_officer.level1 import fresh
from waraps_officer.tasks import (
    WaraPSCommandSignals,
    WaraPSTaskStates,
    HeardServer,
    ExecutingTask,
    find_by_name,
    forget_silent,
    record_from_heartbeat,
)

_FINISHED_TEXT = 'finished'
_STOP = (WaraPSCommandSignals.ABORT, WaraPSCommandSignals.ENOUGH)
_STOP_STATUS = {
    WaraPSCommandSignals.ABORT: WaraPSTaskStates.ABORTED,
    WaraPSCommandSignals.ENOUGH: WaraPSTaskStates.ENOUGH,
}
# Statuses of a task we asked to cancel.
_ENDING = frozenset(_STOP_STATUS.values())
_PAUSE_OR_CONTINUE = (WaraPSCommandSignals.PAUSE, WaraPSCommandSignals.CONTINUE)


class WarapsOfficer:
    def __init__(
        self,
        client_factory: Callable[[str], GentlerActionClient],
        name: str,
        rate_hz: float,
        liveliness_s: float,
        health_timeout_s: float,
        publish_abort: Callable[[], None],
        publish_health: Callable[[int], None],
        publish_exec_response: Callable[[ExecReply | TaskReply], None],
        publish_tst_response: Callable[[ExecReply | TaskReply], None],
        publish_exec_feedback: Callable[[Feedback], None],
        publish_tst_feedback: Callable[[Feedback], None],
        publish_direct_execution_info: Callable[[DirectExecutionInfo], None],
        publish_tst_execution_info: Callable[[TstExecutionInfo], None],
        publish_executing_tasks: Callable[[list[ExecutingRow]], None],
    ) -> None:
        self._client_factory = client_factory
        self._name = name
        self._rate_hz = rate_hz
        self._liveliness_s = liveliness_s
        self._health_timeout_s = health_timeout_s
        self._publish_abort = publish_abort
        self._publish_health = publish_health
        self._publish_exec_response = publish_exec_response
        self._publish_tst_response = publish_tst_response
        self._publish_exec_feedback = publish_exec_feedback
        self._publish_tst_feedback = publish_tst_feedback
        self._publish_direct_execution_info = publish_direct_execution_info
        self._publish_tst_execution_info = publish_tst_execution_info
        self._publish_executing_tasks = publish_executing_tasks
        self.agent_uuid = ''
        self.available: dict[str, HeardServer] = {}
        self.clients: dict[str, object] = {}
        self.executing: list[ExecutingTask] = []
        self._mission: ActiveMission | None = None
        self._health_value: int | None = None
        self._health_stamp_s: float | None = None
        # The executing and TST rows last sent, so a change goes out before the next pulse.
        self._published_rows: list[ExecutingRow] | None = None
        self._published_tsts: tuple[TstRow, ...] | None = None

    # ---- inputs --------------------------------------------------------------

    def learn_agent_uuid(self, heartbeat_json: str) -> bool:
        """Take agent-uuid from the first heartbeat. True once it is known."""
        if self.agent_uuid:
            return True
        try:
            payload = json.loads(heartbeat_json)
        except (json.JSONDecodeError, TypeError):
            return False
        uuid = payload.get('agent-uuid') if isinstance(payload, dict) else None
        if not uuid:
            return False
        self.agent_uuid = uuid
        return True

    def track_action_server(self, ros_name: str, now_s: float) -> None:
        server = record_from_heartbeat(ros_name, now_s)
        if server is None:
            return
        self.available[server.ros_name] = server
        if server.ros_name not in self.clients:
            self.clients[server.ros_name] = self._client_factory(server.ros_name)

    def update_vehicle_health(self, level: int, now_s: float) -> None:
        self._health_value = level
        self._health_stamp_s = now_s

    def handle_exec_command(self, command_json: str, now_s: float) -> None:
        self._dispatch(parse_exec_command(parse_json_object(command_json)), now_s, tst=False)

    def handle_tst_command(self, command_json: str, now_s: float) -> None:
        self._dispatch(parse_tst(parse_json_object(command_json)), now_s, tst=True)

    def abort_all(self, now_s: float) -> None:
        self._stop_all(WaraPSTaskStates.ABORTED, unit=True, retry=True)

    # ---- timer work ----------------------------------------------------------

    def publish_status(self, now_s: float, stamp_s: float) -> None:
        """now_s is the node's clock, for liveliness; stamp_s goes out as the infos' stamp."""
        # A server busy with one of our goals stays known even if it skips heartbeats.
        busy = frozenset(item.ros_name for item in self.executing)
        forget_silent(self.available, now_s, self._liveliness_s, keep=busy)
        self._send_execution_info(stamp_s)
        for task in self.executing:
            text = getattr(task.client.poll(), 'feedback', '')
            self._send_feedback(task, text)
        self._publish_health(self.health())

    def publish_changed_execution_info(self, stamp_s: float) -> None:
        """Publish the execution infos and executing rows, stamped stamp_s, if the task or TST
        rows differ from the last ones published.

        The pulse publishes them every time.
        """
        # A TST's row can change without any task row changing (a unit $enough while its leaves already cancel).
        if (executing_tasks(self.executing) != self._published_rows or
                self._tst_rows() != self._published_tsts):
            self._send_execution_info(stamp_s)

    def health(self) -> int:
        return officer_health(
            self.executing, SMARCActionClient.RUNNING_STATES, SMARCActionClient.States.CANCELLING)

    def advance_tasks(self, now_s: float) -> None:
        if not self._health_ready(now_s) and self.executing:
            word = health_label(self._health_value, fresh(self._health_stamp_s, now_s, self._health_timeout_s))
            self._stop_all(WaraPSTaskStates.ABORTED, unit=False, text=f'vehicle health {word}')
        if self._mission is not None and self._mission.expired(now_s):
            self._abort_mission('mission timeout exceeded')
        for task in list(self.executing):
            self._advance_task(task, now_s)
        self._publish_health(self.health())

    # ---- commands ------------------------------------------------------------

    def _dispatch(
        self,
        command: Rejection | Ping | QueryTask | SignalTask | SignalUnit | StartTask | Mission,
        now_s: float,
        tst: bool,
    ) -> None:
        respond = self._publish_tst_response if tst else self._publish_exec_response
        if isinstance(command, Rejection):
            respond(self._failed_reply(command.com_uuid, command.task_uuid, command.reason))
        elif isinstance(command, Ping):
            respond(ExecReply(self.agent_uuid, command.com_uuid, 'pong'))
        elif isinstance(command, QueryTask):
            task = self._executing_task(command.task_uuid)
            # An unknown uuid gets a sentence, since there is no state to translate.
            response = 'task not found' if task is None else to_feedback_status(task.status)
            respond(ExecReply(self.agent_uuid, command.com_uuid, response, command.task_uuid))
        elif isinstance(command, SignalTask):
            self._signal_task(command)
        elif isinstance(command, SignalUnit):
            self._signal_unit(command, respond)
        elif isinstance(command, StartTask):
            self._start_one(command, now_s)
        elif isinstance(command, Mission):
            self._start_mission(command, now_s)

    def _start_one(self, task: StartTask, now_s: float) -> None:
        # A start-task sent again for a task that runs is refused, but that task has not
        # failed, so there is no failed feedback for its uuid.
        if self._executing_task(task.task_uuid) is not None:
            reply = self._failed_reply(task.com_uuid, task.task_uuid, 'task-uuid already running')
            self._publish_exec_response(reply)
            return
        refusal = self._refusal_for(task.name, now_s)
        if refusal is not None:
            self._send_start_refused(task.com_uuid, task.task_uuid, refusal, tst_uuid=None)
            return
        server = self._server_for(task.name)
        started = ExecutingTask(
            uuid=task.task_uuid,
            name=task.name,
            ros_name=server.ros_name,
            params=task.params,
            description=task.description,
            status=WaraPSTaskStates.STARTED,
            client=self.clients[server.ros_name],
            com_uuid=task.com_uuid,
            tst_uuid=None,
        )
        self.executing.append(started)
        self._publish_exec_response(TaskReply(
            agent_uuid=self.agent_uuid,
            com_uuid=task.com_uuid,
            task_uuid=task.task_uuid,
            response=TaskResponse.RUNNING,
        ))
        # The spec follows the running reply with a starting feedback.
        self._send_feedback(started, '')

    def _start_mission(self, mission: Mission, now_s: float) -> None:
        def reject(reason: str) -> None:
            self._publish_tst_response(self._failed_reply(mission.com_uuid, mission.tst_uuid, reason))

        if self._mission is not None:
            reject('task already executing on a mission')
            return
        for leaf in leaves(mission.root):
            server = self._server_for(leaf.name)
            if server is None:
                reject('task not available')
                return
            busy = self._task_on_server(server.ros_name)
            if busy is not None:
                reject(f'task already executing on {busy.name}')
                return
        if not self._health_ready(now_s):
            reject('vehicle health status is not ok')
            return
        run, first_steps = start_run(mission.root)
        seen = set()
        for leaf in first_steps.start:
            ros_name = self._server_for(leaf.name).ros_name
            if ros_name in seen:
                reject(f'{leaf.name} would run twice at once')
                return
            seen.add(ros_name)
        self._mission = ActiveMission(mission, run, now_s)
        self._publish_tst_response(TaskReply(
            agent_uuid=self.agent_uuid,
            com_uuid=mission.com_uuid,
            task_uuid=mission.tst_uuid,
            response=TaskResponse.RUNNING,
        ))
        if first_steps.done:
            self._stop_mission(TaskResponse.FINISHED, '')
            return
        self._start_leaves(first_steps.start, now_s)

    def _refusal_for(self, name: str, now_s: float) -> str | None:
        if not self._health_ready(now_s):
            return 'vehicle health status is not ok'
        server = self._server_for(name)
        if server is None:
            return 'task not available'
        busy = self._task_on_server(server.ros_name)
        if busy is not None:
            return f'task already executing on {busy.name}'
        return None

    def _task_on_server(self, ros_name: str) -> ExecutingTask | None:
        for task in self.executing:
            if task.ros_name == ros_name:
                return task
        return None

    def _signal_task(self, signal: SignalTask) -> None:
        task = self._executing_task(signal.task_uuid)
        if task is None:
            refusal = self._failed_reply(signal.com_uuid, signal.task_uuid, 'task not in current tasks')
            self._publish_exec_response(refusal)
            return
        if _would_undo_stop(signal.signal, task.status):
            refusal = self._failed_reply(signal.com_uuid, signal.task_uuid, 'task is stopping')
            self._publish_exec_response(refusal)
            return
        paused_or_continued = False
        if signal.signal == WaraPSCommandSignals.PAUSE:
            task.status = WaraPSTaskStates.PAUSED
            paused_or_continued = True
        elif signal.signal == WaraPSCommandSignals.CONTINUE and task.status == WaraPSTaskStates.PAUSED:
            task.status = _status_after_continue(task)
            paused_or_continued = True
        elif signal.signal in _STOP_STATUS:
            status = _STOP_STATUS[signal.signal]
            aborts_leaf = signal.signal == WaraPSCommandSignals.ABORT
            if (
                aborts_leaf
                and self._mission is not None
                and task.tst_uuid == self._mission.tst.tst_uuid
            ):
                # $abort on a leaf of the running TST fails the whole TST.
                self._abort_mission(f'{signal.signal} on {task.name}', signalled=task)
            # Cancel the signalled task. When it ends, _end_task moves its TST on:
            # after $enough its seq starts the next child, after $abort it counts as failed.
            self._mark_stopping(task, status, reason=signal.signal)
        # The spec answers an accepted signal with running. After $abort or $enough the task's
        # own failed or finished follows when its server has answered the cancel.
        self._publish_exec_response(TaskReply(
            agent_uuid=self.agent_uuid,
            com_uuid=signal.com_uuid,
            task_uuid=signal.task_uuid,
            response=TaskResponse.RUNNING,
        ))
        # The spec follows it with the task's new status. A stop already sent its cancelling feedback.
        if paused_or_continued:
            self._send_feedback(task, signal.signal)

    def _signal_unit(self, signal: SignalUnit, respond: Callable[[ExecReply], None]) -> None:
        changed: list[ExecutingTask] = []
        if signal.signal == WaraPSCommandSignals.PAUSE:
            # Pausing a task we already asked to cancel would drop that cancel.
            for task in self.executing:
                if task.status not in _ENDING:
                    task.status = WaraPSTaskStates.PAUSED
                    changed.append(task)
        elif signal.signal == WaraPSCommandSignals.CONTINUE:
            for task in self.executing:
                if task.status == WaraPSTaskStates.PAUSED:
                    task.status = _status_after_continue(task)
                    changed.append(task)
        respond(ExecReply(self.agent_uuid, signal.com_uuid, 'ok'))
        for task in changed:
            self._send_feedback(task, signal.signal)
        if signal.signal in _STOP:
            self._stop_all(
                _STOP_STATUS[signal.signal],
                unit=signal.signal == WaraPSCommandSignals.ABORT,
                text=signal.signal,
                retry=True,
            )

    def _stop_all(
        self,
        status: WaraPSTaskStates,
        unit: bool,
        text: str | None = None,
        retry: bool = False,
    ) -> None:
        """unit also publishes smarc/abort. retry sends a cancel again to a task whose server refused it.

        Each task stays in executing until its server answers the cancel.
        """
        if unit:
            self._publish_abort()
        for task in list(self.executing):
            if task.cancel_refused and not retry:
                if task.stop_reason == text:
                    continue
                task.cancel_refused = False
            if retry:
                task.cancel_refused = False
            if task.status in _ENDING:
                # An abort ($abort, or bad vehicle health) turns a task cancelling after $enough
                # into an aborted one. Nothing turns an aborted one back.
                if status == WaraPSTaskStates.ABORTED and task.status == WaraPSTaskStates.ENOUGH:
                    self._mark_stopping(task, status, text)
                    continue
                if not retry and task.client.poll().cancel_refused:
                    continue
                _cancel(task)
                continue
            self._mark_stopping(task, status, text)
        mission_response = TaskResponse.FINISHED if status == WaraPSTaskStates.ENOUGH else TaskResponse.FAILED
        self._stop_mission(mission_response, text or 'aborted')

    # ---- one executing task --------------------------------------------------

    def _advance_task(self, task: ExecutingTask, now_s: float) -> None:
        report = task.client.poll()
        state = report.state
        # The server refused the cancel and the goal keeps running. Say so once and mark the
        # task running again. Only a new stop sends another cancel: bad vehicle health, the
        # TST timeout, $abort or $enough.
        if report.cancel_refused and not task.cancel_refused:
            if task.status != WaraPSTaskStates.PAUSED:
                task.status = WaraPSTaskStates.RUNNING
            task.cancel_refused = True
            self._send_feedback(task, 'cancel refused: action still running')
            return
        # We asked to cancel this task. It leaves executing once the server answers.
        if task.status in _ENDING:
            self._wait_for_cancel_answer(task, report, now_s)
            return
        # A ROS action cannot pause, so a paused task cancels its goal and sends a new one on
        # $continue. A client back at READY after a pause just waits for that $continue.
        if task.status == WaraPSTaskStates.PAUSED:
            if state in SMARCActionClient.RUNNING_STATES:
                if not task.cancel_refused:
                    task.client.cancel()
                return
            if state is SMARCActionClient.States.CANCELLED:
                task.client.get_ready()
                return
            if state is SMARCActionClient.States.READY:
                return
        # A new or resumed task has not sent its goal yet. If its server stopped answering,
        # check that it is up first, so the goal is not sent to a server that is gone.
        if task.status in (WaraPSTaskStates.STARTED, WaraPSTaskStates.RESUMED):
            if state is SMARCActionClient.States.DISCONNECTED:
                task.client.server_alive(timeout_s=0.0)
            elif state is SMARCActionClient.States.READY:
                if task.client.send(json.dumps(task.params)):
                    task.status = WaraPSTaskStates.RUNNING
            return
        # The goal runs until its server ends it. The officer puts no time limit on a task:
        # a params.timeout goes to the server inside the goal.
        if state is SMARCActionClient.States.DONE:
            task.status = WaraPSTaskStates.FINISHED
            self._end_task(task, _FINISHED_TEXT, now_s)
        elif state in SMARCActionClient.FAILURE_STATES:
            task.status = WaraPSTaskStates.ERROR
            self._end_task(task, _failure_reason(report), now_s)

    def _wait_for_cancel_answer(self, task: ExecutingTask, report: ClientReport, now_s: float) -> None:
        state = report.state
        # The server has not answered yet. _cancel sends nothing while a cancel is waiting
        # for its answer, so this does not send a second one.
        if state in SMARCActionClient.RUNNING_STATES:
            _cancel(task)
            return
        # The server cancelled the goal, or the goal was never sent.
        if state is SMARCActionClient.States.CANCELLED or state is SMARCActionClient.States.READY:
            text = f'cancelled: {task.stop_reason}' if task.stop_reason else 'cancelled'
        # The goal finished before the cancel reached the server, so the task finished.
        elif state is SMARCActionClient.States.DONE:
            task.status = WaraPSTaskStates.FINISHED
            text = _FINISHED_TEXT
        else:
            task.status = WaraPSTaskStates.ERROR
            text = _failure_reason(report)
        self._end_task(task, text, now_s)

    def _end_task(self, task: ExecutingTask, text: str, now_s: float) -> None:
        """Send the task's last feedback and final response, remove it, and move its TST on.

        A task stopped with $enough ends finished and one stopped with $abort ends failed,
        as the WARA-PS spec says. On failed, text is the fail-reason.
        """
        self._send_feedback(task, text)
        ended = WaraPSTaskStates.FINISHED if task.status == WaraPSTaskStates.ENOUGH else task.status
        if ended == WaraPSTaskStates.FINISHED:
            self._send_response(task, TaskResponse.FINISHED, '')
        else:
            self._send_response(task, TaskResponse.FAILED, text)
            if self._mission is not None:
                self._mission.note_failure(task.uuid, task.name, text)
        self._remove_from_executing(task)
        self._continue_mission_after(task, ended, now_s)
        self._finish_mission()

    def _continue_mission_after(self, task: ExecutingTask, ended: str, now_s: float) -> None:
        if self._mission is None or not self._mission.run_has_leaf(task.uuid):
            return
        step = next_after_leaf(self._mission.run, task.uuid, ended)
        self._apply_mission_step(step, task.name, ended, now_s)

    def _apply_mission_step(self, step: NextSteps, ended_name: str, ended_status: str, now_s: float) -> None:
        """Cancel and start what follows leaf ended_name ending with ended_status.

        Ends the TST if no leaf is left to run.
        """
        self._cancel_siblings(step.cancel, ended_name, ended_status)
        self._start_leaves(step.start, now_s)
        # A leaf that failed to start in _start_leaves may already have ended the TST.
        run = self._live_run()
        if step.done and run is not None:
            succeeded = run.root.phase is Phase.DONE
            response = TaskResponse.FINISHED if succeeded else TaskResponse.FAILED
            self._stop_mission(response, 'mission failed')

    def _stop_mission(self, response: TaskResponse, fail_reason: str) -> None:
        """Start no more leaves of the TST.

        Its final response goes out once all its running leaves have answered their
        cancels; until then a new start-tst is refused.
        """
        if self._mission is not None and self._mission.stop(response, fail_reason):
            self._finish_mission()

    def _abort_mission(self, reason: str, signalled: ExecutingTask | None = None) -> None:
        """Fail the running TST with reason, and abort its leaves that are still running.

        Only this TST's leaves are aborted; a direct task is not part of it. signalled is a
        leaf the caller aborts itself, with its own reason, after the others.
        """
        tst_uuid = self._mission.tst.tst_uuid
        # Mark the TST failed first, so none of its leaves start from here on.
        self._stop_mission(TaskResponse.FAILED, reason)
        for task in list(self.executing):
            if task is signalled or task.tst_uuid != tst_uuid:
                continue
            # A leaf already being aborted keeps its first reason.
            # One stopping after $enough is turned into an abort.
            if task.status == WaraPSTaskStates.ABORTED:
                continue
            self._mark_stopping(task, WaraPSTaskStates.ABORTED, reason)

    def _finish_mission(self) -> None:
        """Send the TST's final response once it has stopped and none of its leaves is executing."""
        mission = self._mission
        if mission is None or mission.run is not None:
            return
        if any(task.tst_uuid == mission.tst.tst_uuid for task in self.executing):
            return
        self._mission = None
        self._publish_tst_response(mission.final_reply(self.agent_uuid))

    def _cancel_siblings(self, uuids: list[str], ended_name: str, ended_status: str) -> None:
        """Cancel a conc's other children after its child ended_name ended with ended_status.

        A conc cancels them when one child finishes under stop-on-first (they end finished,
        as with $enough) or when one child fails (they end failed, as with $abort).
        """
        if not uuids:
            return
        if ended_status == WaraPSTaskStates.FINISHED:
            status, reason = WaraPSTaskStates.ENOUGH, 'stop-on-first'
        else:
            status, reason = WaraPSTaskStates.ABORTED, f'{ended_name} failed'
        wanted = set(uuids)
        for task in list(self.executing):
            if task.uuid not in wanted:
                continue
            self._mark_stopping(task, status, reason)

    def _mark_stopping(self, task: ExecutingTask, status: WaraPSTaskStates, reason: str | None) -> None:
        """The task stays in executing until _wait_for_cancel_answer ends it."""
        task.status = status
        task.cancel_refused = False
        task.stop_reason = reason
        _cancel(task)
        if reason is not None:
            self._send_feedback(task, f'cancelling: {reason}')

    def _start_leaves(self, to_start: tuple[Leaf, ...], now_s: float) -> None:
        """A leaf that cannot start fails right away. That can cancel the rest of its conc, or
        end the TST, before the leaves after it in this list are started. Those leaves were
        never sent, so they are skipped, and the TST counts them as ended so it does not
        wait for them.
        """
        failed_to_start = ''
        for leaf in to_start:
            run = self._live_run()
            if run is None:
                return
            if run.by_uuid[leaf.task_uuid].phase is Phase.STOPPING:
                step = next_after_leaf(run, leaf.task_uuid, WaraPSTaskStates.ABORTED)
                self._apply_mission_step(step, failed_to_start, WaraPSTaskStates.ABORTED, now_s)
                continue
            if not self._start_leaf(leaf, now_s):
                failed_to_start = leaf.name

    def _start_leaf(self, leaf: Leaf, now_s: float) -> bool:
        """Add one leaf to executing, or fail it right away if its server is gone or busy.

        True if it was added.
        """
        tst = self._mission.tst
        server = self._server_for(leaf.name)
        busy = None if server is None else self._task_on_server(server.ros_name)
        if server is None or busy is not None:
            reason = 'task not available' if busy is None else f'task already executing on {busy.name}'
            self._send_start_refused(tst.com_uuid, leaf.task_uuid, reason, tst_uuid=tst.tst_uuid)
            self._mission.note_failure(leaf.task_uuid, leaf.name, reason)
            if self._mission.run_has_leaf(leaf.task_uuid):
                step = next_after_leaf(self._mission.run, leaf.task_uuid, WaraPSTaskStates.ERROR)
                self._apply_mission_step(step, leaf.name, WaraPSTaskStates.ERROR, now_s)
            return False
        task = ExecutingTask(
            uuid=leaf.task_uuid,
            name=leaf.name,
            ros_name=server.ros_name,
            params=leaf.params,
            description=leaf.description,
            status=WaraPSTaskStates.STARTED,
            client=self.clients[server.ros_name],
            com_uuid=tst.com_uuid,
            tst_uuid=tst.tst_uuid,
        )
        self.executing.append(task)
        # Each leaf gets a running response when it starts, so the commander sees it
        # start before it ends, and the starting feedback that follows it in the spec.
        self._send_response(task, TaskResponse.RUNNING, '')
        self._send_feedback(task, '')
        return True

    def _remove_from_executing(self, task: ExecutingTask) -> None:
        if task in self.executing:
            self.executing.remove(task)
        task.client.get_ready()

    def _send_feedback(self, task: ExecutingTask, text: str) -> None:
        message = Feedback(
            agent_uuid=self.agent_uuid,
            com_uuid=task.com_uuid,
            task_uuid=task.uuid,
            feedback=text,
            status=task.status,
            tst_uuid=task.tst_uuid,
        )
        if task.tst_uuid:
            self._publish_tst_feedback(message)
        else:
            self._publish_exec_feedback(message)

    def _send_start_refused(self, com_uuid: str, task_uuid: str, reason: str, tst_uuid: str | None) -> None:
        """Publish failed feedback carrying reason for a task that never ran, then the failed reply."""
        feedback = Feedback(
            agent_uuid=self.agent_uuid,
            com_uuid=com_uuid,
            task_uuid=task_uuid,
            feedback=reason,
            status=WaraPSTaskStates.ERROR,
            tst_uuid=tst_uuid,
        )
        reply = self._failed_reply(com_uuid, task_uuid, reason)
        if tst_uuid is None:
            self._publish_exec_feedback(feedback)
            self._publish_exec_response(reply)
        else:
            self._publish_tst_feedback(feedback)
            self._publish_tst_response(reply)

    def _send_execution_info(self, stamp_s: float) -> None:
        available = list(self.available.values())
        direct = direct_execution_info(self._name, self._rate_hz, stamp_s, available, self.executing)
        tsts = self._tst_rows()
        tst = TstExecutionInfo(self._name, self._rate_hz, stamp_s, tsts)
        rows = executing_tasks(self.executing)
        self._publish_direct_execution_info(direct)
        self._publish_tst_execution_info(tst)
        self._publish_executing_tasks(rows)
        self._published_rows = rows
        self._published_tsts = tsts

    def _tst_rows(self) -> tuple[TstRow, ...]:
        if self._mission is None:
            return ()
        return (TstRow(self._mission.tst.tst_uuid, self._mission.end_response),)

    def _send_response(self, task: ExecutingTask, response: TaskResponse, fail_reason: str) -> None:
        message = TaskReply(self.agent_uuid, task.com_uuid, task.uuid, response, fail_reason)
        if task.tst_uuid:
            self._publish_tst_response(message)
        else:
            self._publish_exec_response(message)

    def _failed_reply(self, com_uuid: str, task_uuid: str, reason: str) -> TaskReply:
        return TaskReply(self.agent_uuid, com_uuid, task_uuid, TaskResponse.FAILED, reason)

    # ---- lookups -------------------------------------------------------------

    def _server_for(self, name: str) -> HeardServer | None:
        return find_by_name(self.available, name)

    def _executing_task(self, task_uuid: str) -> ExecutingTask | None:
        for task in self.executing:
            if task.uuid == task_uuid:
                return task
        return None

    def _live_run(self) -> MissionRun | None:
        """None when there is no TST, or once it has stopped."""
        return None if self._mission is None else self._mission.run

    def _health_ready(self, now_s: float) -> bool:
        return health_is_ready(self._health_value, self._health_stamp_s, now_s, self._health_timeout_s)


def _would_undo_stop(signal: str, status: str) -> bool:
    """True if this signal is refused on a task we asked to cancel.

    $pause would leave the task paused with its cancel still waiting for an answer, and
    $continue has nothing to resume. $enough after $abort would turn a failed task into a
    finished one. $abort after $enough is allowed: it turns a finished end into a failed one.
    """
    if status not in _ENDING:
        return False
    if signal in _PAUSE_OR_CONTINUE:
        return True
    return signal == WaraPSCommandSignals.ENOUGH and status == WaraPSTaskStates.ABORTED


def _status_after_continue(task: ExecutingTask) -> WaraPSTaskStates:
    """Still running if the server refused the pause's cancel; otherwise a new goal is sent."""
    if task.client.state is SMARCActionClient.States.RUNNING:
        return WaraPSTaskStates.RUNNING
    return WaraPSTaskStates.RESUMED


def _failure_reason(report: ClientReport) -> str:
    """The server's own reason; without one, the spec's "Execution error" and how the goal ended."""
    return report.failure_reason or f'Execution error: action {report.state.value}'


def _cancel(task: ExecutingTask) -> None:
    report = task.client.poll()
    if report.state in SMARCActionClient.RUNNING_STATES and report.state is not SMARCActionClient.States.CANCELLING:
        task.client.cancel()
