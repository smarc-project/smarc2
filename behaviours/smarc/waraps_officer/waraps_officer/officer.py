"""The WARA-PS officer: runs single tasks (level 2) and TSTs (level 3) on the action servers.

``WarapsOfficer`` has no rclpy. The node in ``ros2waraps_officer.py`` gives it
one function per topic it publishes on, and calls it on a timer. A task is
refused while its action server is busy with another one. In a TST, a ``seq``
starts its next child when the current one finishes, and a ``conc`` starts all
its children together.
"""

import json
from collections.abc import Callable
from dataclasses import replace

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
    parse_tst,
)
from waraps_officer.health import health_is_ready, health_label, officer_health
from waraps_officer.mission_run import MissionRun, NextSteps, Phase, next_after_leaf, start_run
from waraps_officer.replies import (
    ExecReply,
    ExecutingRow,
    ExecutionInfo,
    ExecutionInfoKind,
    Feedback,
    TaskReply,
    TaskResponse,
    execution_info,
    executing_tasks,
)
from waraps_officer.level1 import fresh
from waraps_officer.tasks import (
    WaraPSCommandSignals,
    WaraPSTaskStates,
    AvailableTask,
    ExecutingTask,
    waraps_task_name,
)

# The last feedback of a task that finished, sent in place of the server's last progress line.
_FINISHED_TEXT = 'finished'
_STOP = (WaraPSCommandSignals.ABORT, WaraPSCommandSignals.ENOUGH)
_STOP_STATUS = {
    WaraPSCommandSignals.ABORT: WaraPSTaskStates.ABORTED,
    WaraPSCommandSignals.ENOUGH: WaraPSTaskStates.ENOUGH,
}
# Statuses of a task we asked to cancel. It stays in executing until its server answers the cancel.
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
        publish_direct_execution_info: Callable[[ExecutionInfo], None],
        publish_tst_execution_info: Callable[[ExecutionInfo], None],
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
        self.available: dict[str, AvailableTask] = {}
        self.clients: dict[str, object] = {}
        self.executing: list[ExecutingTask] = []
        self._mission: Mission | None = None
        self._run: MissionRun | None = None
        self._mission_started_s: float | None = None
        self._mission_fail_reason: str | None = None
        self._mission_end: TaskResponse | None = None
        self._health_value: int | None = None
        self._health_stamp_s: float | None = None

    # ---- things other nodes say --------------------------------------------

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
        ros_name = (ros_name or '').strip()
        if not ros_name:
            return
        name = waraps_task_name(ros_name)
        self.available[ros_name] = AvailableTask(name, ros_name, now_s)
        if ros_name not in self.clients:
            self.clients[ros_name] = self._client_factory(ros_name)

    def update_vehicle_health(self, level: int, now_s: float) -> None:
        self._health_value = level
        self._health_stamp_s = now_s

    def handle_exec_command(self, command_json: str, now_s: float) -> None:
        self._dispatch(parse_exec_command(_load(command_json)), now_s, tst=False)

    def handle_tst_command(self, command_json: str, now_s: float) -> None:
        self._dispatch(parse_tst(_load(command_json)), now_s, tst=True)

    def abort_all(self, now_s: float) -> None:
        self._stop_all(WaraPSTaskStates.ABORTED, unit=True, retry=True)

    # ---- time ---------------------------------------------------------------

    def publish_status(self, now_s: float) -> None:
        self._forget_silent_servers(now_s)
        available = list(self.available.values())
        direct = execution_info(ExecutionInfoKind.DIRECT, self._name, self._rate_hz, now_s, available, self.executing)
        tst = replace(direct, kind=ExecutionInfoKind.TST)
        self._publish_direct_execution_info(direct)
        self._publish_tst_execution_info(tst)
        self._publish_executing_tasks(executing_tasks(self.executing))
        for task in self.executing:
            text = getattr(task.client.poll(), 'feedback', '')
            self._send_feedback(task, text)
        self._publish_health(self.health())

    def health(self) -> int:
        return officer_health(
            self.executing, SMARCActionClient.RUNNING_STATES, SMARCActionClient.States.CANCELLING)

    def advance_tasks(self, now_s: float) -> None:
        if not self._health_ready(now_s) and self.executing:
            word = health_label(self._health_value, fresh(self._health_stamp_s, now_s, self._health_timeout_s))
            self._stop_all(WaraPSTaskStates.ABORTED, unit=False, text=f'vehicle health {word}')
        if self._mission_expired(now_s):
            self._stop_all(WaraPSTaskStates.ABORTED, unit=False, text='mission timeout exceeded')
        for task in list(self.executing):
            self._advance_task(task, now_s)
        self._publish_health(self.health())

    # ---- commands -----------------------------------------------------------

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
            respond(ExecReply(self.agent_uuid, command.com_uuid, self._status_of(command.task_uuid)))
        elif isinstance(command, SignalTask):
            self._signal_task(command)
        elif isinstance(command, SignalUnit):
            self._signal_unit(command, respond)
        elif isinstance(command, StartTask):
            self._start_one(command, now_s)
        elif isinstance(command, Mission):
            self._start_mission(command, now_s)

    def _start_one(self, task: StartTask, now_s: float) -> None:
        refusal = self._refusal_for(task.name, now_s)
        if refusal is not None:
            self._publish_exec_response(self._failed_reply(task.com_uuid, task.task_uuid, refusal))
            return
        server = self._server_for(task.name)
        self.executing.append(ExecutingTask(
            uuid=task.task_uuid,
            name=task.name,
            ros_name=server.ros_name,
            params=task.params,
            description=task.description,
            status=WaraPSTaskStates.STARTED,
            client=self.clients[server.ros_name],
            com_uuid=task.com_uuid,
            tst_uuid=None,
        ))
        self._publish_exec_response(TaskReply(
            agent_uuid=self.agent_uuid,
            com_uuid=task.com_uuid,
            task_uuid=task.task_uuid,
            response=TaskResponse.RUNNING,
        ))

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
        self._mission = mission
        self._mission_started_s = now_s
        self._run = run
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
        task = next((item for item in self.executing if item.uuid == signal.task_uuid), None)
        if task is None:
            refusal = self._failed_reply(signal.com_uuid, signal.task_uuid, 'task not in current tasks')
            self._publish_exec_response(refusal)
            return
        if _would_undo_stop(signal.signal, task.status):
            refusal = self._failed_reply(signal.com_uuid, signal.task_uuid, 'task is stopping')
            self._publish_exec_response(refusal)
            return
        if signal.signal == WaraPSCommandSignals.PAUSE:
            task.status = WaraPSTaskStates.PAUSED
        elif signal.signal == WaraPSCommandSignals.CONTINUE and task.status == WaraPSTaskStates.PAUSED:
            task.status = _status_after_continue(task)
        elif signal.signal in _STOP_STATUS:
            # $enough on a TST leaf is treated like the leaf finishing: its seq goes on to the
            # next child. $abort is treated like the leaf failing: the TST fails and its other
            # running leaves are aborted. $abort on a single task leaves a TST running beside it
            # alone. _stop_mission clears self._run, so the TST's leaves are found by tst_uuid.
            status = _STOP_STATUS[signal.signal]
            aborts_leaf = signal.signal == WaraPSCommandSignals.ABORT
            if aborts_leaf and self._mission is not None and task.tst_uuid == self._mission.tst_uuid:
                reason = f'{signal.signal} on {task.name}'
                self._stop_mission(TaskResponse.FAILED, reason)
                for sibling in self.executing:
                    if sibling is task or sibling.tst_uuid != task.tst_uuid:
                        continue
                    if sibling.status == WaraPSTaskStates.ABORTED:
                        continue
                    self._mark_stopping(sibling, status, reason)
            self._mark_stopping(task, status, reason=signal.signal)
        self._publish_exec_response(ExecReply(self.agent_uuid, signal.com_uuid, 'ok'))

    def _signal_unit(self, signal: SignalUnit, respond: Callable[[ExecReply], None]) -> None:
        if signal.signal == WaraPSCommandSignals.PAUSE:
            # Pausing a task we already asked to cancel would drop that cancel.
            for task in self.executing:
                if task.status not in _ENDING:
                    task.status = WaraPSTaskStates.PAUSED
        elif signal.signal == WaraPSCommandSignals.CONTINUE:
            for task in self.executing:
                if task.status == WaraPSTaskStates.PAUSED:
                    task.status = _status_after_continue(task)
        respond(ExecReply(self.agent_uuid, signal.com_uuid, 'ok'))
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
        """Cancel every executing task.

        Each one stays in executing until its server answers the cancel.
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

    # ---- one executing task -------------------------------------------------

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
            self._see_cancel_through(task, report, now_s)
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

    def _see_cancel_through(self, task: ExecutingTask, report: ClientReport, now_s: float) -> None:
        """Called each tick while a cancel is out; ends the task once the server has answered."""
        state = report.state
        # The server has not answered yet. _cancel sends nothing while a cancel is waiting
        # for its answer, so this does not send a second one.
        if state in SMARCActionClient.RUNNING_STATES:
            _cancel(task)
            return
        # The server cancelled the goal.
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
        as the WARA-PS spec says. Its TST takes that the same as a leaf that finished or
        failed. On failed, text is the fail-reason.
        """
        self._send_feedback(task, text)
        ended = WaraPSTaskStates.FINISHED if task.status == WaraPSTaskStates.ENOUGH else task.status
        if ended == WaraPSTaskStates.FINISHED:
            self._send_response(task, TaskResponse.FINISHED, '')
        else:
            self._send_response(task, TaskResponse.FAILED, text)
            self._note_mission_failure(task.uuid, task.name, text)
        self._remove_from_executing(task)
        self._continue_mission_after(task, ended, now_s)
        self._end_mission_once_drained()

    def _continue_mission_after(self, task: ExecutingTask, ended: str, now_s: float) -> None:
        if self._run is None or task.uuid not in self._run.by_uuid:
            return
        self._apply_mission_step(next_after_leaf(self._run, task.uuid, ended), task.name, ended, now_s)

    def _apply_mission_step(self, step: NextSteps, ended_name: str, ended_status: str, now_s: float) -> None:
        """Cancel and start what follows leaf ended_name ending with ended_status.

        Ends the TST if no leaf is left to run.
        """
        self._cancel_siblings(step.cancel, ended_name, ended_status)
        self._start_leaves(step.start, now_s)
        # A leaf that failed to start in _start_leaves may already have ended the TST.
        if step.done and self._run is not None:
            succeeded = self._run.root.phase is Phase.DONE
            response = TaskResponse.FINISHED if succeeded else TaskResponse.FAILED
            self._stop_mission(response, 'mission failed')

    def _note_mission_failure(self, task_uuid: str, task_name: str, reason: str) -> None:
        """Keep the first failed leaf as the TST's fail-reason, in case the TST fails."""
        if self._run is None or task_uuid not in self._run.by_uuid or self._mission_fail_reason is not None:
            return
        self._mission_fail_reason = f'{task_name}: {reason}'

    def _stop_mission(self, response: TaskResponse, fail_reason: str) -> None:
        """Start no more leaves, and remember whether the TST finished or failed.

        The TST's own final response goes out once all its running leaves have answered
        their cancels; until then a new start-tst is refused. The fail-reason is the first
        one given, so it names the leaf that failed and not the cancels after it. A TST
        ending finished can still be turned failed by an abort ($abort, or bad vehicle
        health); a failed one stays failed.
        """
        if self._mission is None:
            return
        if self._run is not None:
            self._run = None
            self._mission_end = response
        elif response is TaskResponse.FAILED and self._mission_end is TaskResponse.FINISHED:
            self._mission_end = response
        else:
            return
        if response is TaskResponse.FAILED:
            self._mission_fail_reason = self._mission_fail_reason or fail_reason
        self._end_mission_once_drained()

    def _end_mission_once_drained(self) -> None:
        """Send the TST's final response once none of its leaves is executing.

        A finished TST has no fail-reason.
        """
        mission = self._mission
        if mission is None or self._run is not None:
            return
        if any(task.tst_uuid == mission.tst_uuid for task in self.executing):
            return
        response = self._mission_end
        reason = self._mission_fail_reason if response is TaskResponse.FAILED else ''
        self._mission = None
        self._mission_fail_reason = None
        self._mission_end = None
        self._publish_tst_response(TaskReply(
            agent_uuid=self.agent_uuid,
            com_uuid=mission.com_uuid,
            task_uuid=mission.tst_uuid,
            response=response,
            fail_reason=reason,
        ))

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
        """Set the task's stop status and reason, cancel its goal, and send `cancelling: <reason>`.

        The feedback is only sent when there is a reason. The task stays in executing until
        _see_cancel_through ends it.
        """
        task.status = status
        task.cancel_refused = False
        task.stop_reason = reason
        _cancel(task)
        if reason is not None:
            self._send_feedback(task, f'cancelling: {reason}')

    def _start_leaves(self, to_start: tuple[Leaf, ...], now_s: float) -> None:
        """Start these leaves, which the TST starts together.

        A leaf that cannot start fails right away. That can cancel the rest of its conc, or
        end the TST, before the leaves after it in this list are started. Those leaves were
        never sent, so they are skipped, and the TST counts them as ended so it does not
        wait for them.
        """
        # A leaf here is skipped only because an earlier leaf in this list failed to start.
        # Anything cancelled because of that names the failed leaf.
        failed_to_start = ''
        for leaf in to_start:
            if self._run is None:
                return
            if self._run.by_uuid[leaf.task_uuid].phase is Phase.STOPPING:
                step = next_after_leaf(self._run, leaf.task_uuid, WaraPSTaskStates.ABORTED)
                self._apply_mission_step(step, failed_to_start, WaraPSTaskStates.ABORTED, now_s)
                continue
            if not self._start_leaf(leaf, now_s):
                failed_to_start = leaf.name

    def _start_leaf(self, leaf: Leaf, now_s: float) -> bool:
        """Add one leaf to executing, or fail it right away if its server is gone or busy.

        True if it was added.
        """
        mission = self._mission
        server = self._server_for(leaf.name)
        busy = None if server is None else self._task_on_server(server.ros_name)
        if server is None or busy is not None:
            reason = 'task not available' if busy is None else f'task already executing on {busy.name}'
            self._publish_tst_feedback(Feedback(
                agent_uuid=self.agent_uuid,
                task_uuid=leaf.task_uuid,
                feedback=reason,
                status=WaraPSTaskStates.ERROR,
                tst_uuid=mission.tst_uuid,
            ))
            self._publish_tst_response(self._failed_reply(mission.com_uuid, leaf.task_uuid, reason))
            self._note_mission_failure(leaf.task_uuid, leaf.name, reason)
            if self._run is not None and leaf.task_uuid in self._run.by_uuid:
                step = next_after_leaf(self._run, leaf.task_uuid, WaraPSTaskStates.ERROR)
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
            com_uuid=mission.com_uuid,
            tst_uuid=mission.tst_uuid,
        )
        self.executing.append(task)
        # Each leaf gets a running response when it starts, so the commander sees it
        # start before it ends.
        self._send_response(task, TaskResponse.RUNNING, '')
        return True

    def _remove_from_executing(self, task: ExecutingTask) -> None:
        if task in self.executing:
            self.executing.remove(task)
        task.client.get_ready()

    def _send_feedback(self, task: ExecutingTask, text: str) -> None:
        """A TST leaf's feedback goes on the TST feedback topic, a single task's on the exec one."""
        message = Feedback(
            agent_uuid=self.agent_uuid,
            task_uuid=task.uuid,
            feedback=text,
            status=task.status,
            tst_uuid=task.tst_uuid,
        )
        if task.tst_uuid:
            self._publish_tst_feedback(message)
        else:
            self._publish_exec_feedback(message)

    def _send_response(self, task: ExecutingTask, response: TaskResponse, fail_reason: str) -> None:
        """A TST leaf's response goes on the TST response topic, a single task's on the exec one."""
        message = TaskReply(self.agent_uuid, task.com_uuid, task.uuid, response, fail_reason)
        if task.tst_uuid:
            self._publish_tst_response(message)
        else:
            self._publish_exec_response(message)

    def _failed_reply(self, com_uuid: str, task_uuid: str, reason: str) -> TaskReply:
        """A failed response, for a refusal or a failure. Its response-to is com_uuid."""
        return TaskReply(self.agent_uuid, com_uuid, task_uuid, TaskResponse.FAILED, reason)

    # ---- lookups ------------------------------------------------------------

    def _server_for(self, name: str) -> AvailableTask | None:
        for task in self.available.values():
            if task.name == name:
                return task
        return None

    def _status_of(self, task_uuid: str) -> str:
        for task in self.executing:
            if task.uuid == task_uuid:
                return task.status
        return 'task not found'

    def _forget_silent_servers(self, now_s: float) -> None:
        # A server running one of our goals is kept even if it misses heartbeats.
        busy = {item.ros_name for item in self.executing}
        stale = [ros_name for ros_name, task in self.available.items()
                 if now_s - task.last_seen > self._liveliness_s and ros_name not in busy]
        for ros_name in stale:
            self.available.pop(ros_name, None)

    def _mission_expired(self, now_s: float) -> bool:
        # A TST that is already stopping is only waiting for its cancels,
        # so the timeout no longer applies.
        if self._mission is None or self._run is None or self._mission_started_s is None:
            return False
        return now_s - self._mission_started_s > self._mission.timeout_s

    def _health_ready(self, now_s: float) -> bool:
        return health_is_ready(self._health_value, self._health_stamp_s, now_s, self._health_timeout_s)


def _load(text: str) -> dict:
    try:
        payload = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _would_undo_stop(signal: str, status: str) -> bool:
    """True if this signal is refused on a task we asked to cancel.

    $pause would leave the task paused with its cancel still out, and $continue has
    nothing to resume. $enough after $abort would turn a failed task into a finished one.
    $abort after $enough is allowed: it turns a finished end into a failed one.
    """
    if status not in _ENDING:
        return False
    if signal in _PAUSE_OR_CONTINUE:
        return True
    return signal == WaraPSCommandSignals.ENOUGH and status == WaraPSTaskStates.ABORTED


def _status_after_continue(task: ExecutingTask) -> WaraPSTaskStates:
    """The status after $continue.

    Still running if the server refused the pause's cancel; otherwise a new goal is sent.
    """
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
