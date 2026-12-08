"""Call a smarc_msgs/srv/BaseService server and read the reply from your own loop.

    client = GentlerServiceClient(node, 'smarc/srv/geofence')
    params = {
        'waypoints': [{'latitude': 58.840, 'longitude': 17.651},
                      {'latitude': 58.841, 'longitude': 17.653},
                      {'latitude': 58.839, 'longitude': 17.654}],
        'ceiling-altitude': 0.0,
        'floor-altitude': -20.0,
    }
    if client.server_alive() and client.call(params, task_uuid='1234'):
        report = client.poll()
        while report.waiting:
            ...                       # spin, sleep, whatever your loop does
            report = client.poll()
        if report.state is ServiceClientState.DISCONNECTED:
            print('the server left')
        elif not report.accepted:
            print(report.failure_reason)
    client.get_ready()                # forget this reply, so call() works again

The future stays in this class. poll() is the reply.
"""

import enum
import json
import threading
from dataclasses import dataclass

from rclpy.node import Node
from rclpy.task import Future

from smarc_msgs.srv import BaseService


class ServiceClientState(enum.Enum):
    DISCONNECTED = 'DISCONNECTED'
    READY = 'READY'
    WAITING = 'WAITING'
    ANSWERED = 'ANSWERED'

    def __str__(self) -> str:
        return self.name


@dataclass(frozen=True)
class ServiceReport:
    """What poll() returns. accepted and failure_reason are the reply, and they stay empty until answered."""

    state: ServiceClientState
    accepted: bool
    failure_reason: str

    @property
    def waiting(self) -> bool:
        return self.state is ServiceClientState.WAITING

    @property
    def answered(self) -> bool:
        return self.state is ServiceClientState.ANSWERED


class GentlerServiceClient:
    def __init__(self, node: Node, service_name: str) -> None:
        self._node = node
        self._client = node.create_client(BaseService, service_name)
        # call() looks for the server once when it is DISCONNECTED. It does not wait.
        self._state = ServiceClientState.DISCONNECTED
        self._generation = 0
        self._accepted = False
        self._failure_reason = ''
        # The reply runs as an executor task with no callback group, so under a
        # MultiThreadedExecutor it can run beside call(), get_ready() or poll().
        # Reentrant: a future that is already done runs its callback inside call().
        self._state_lock = threading.RLock()

    @property
    def state(self) -> ServiceClientState:
        with self._state_lock:
            return self._state

    def server_alive(self, timeout_s: float = 1.0) -> bool:
        """Wait up to timeout_s for the server. True if it is there.

        DISCONNECTED becomes READY. WAITING and ANSWERED stay as they are.
        False and DISCONNECTED when it is not, unless a call is already in flight or a reply is waiting to be read.
        The wait is wall time, so it ends while the sim clock is paused.
        """
        # rclpy's wait_for_service counts this timeout with Python's time.sleep.
        # The sleep stays outside the lock.
        found = self._client.wait_for_service(timeout_sec=timeout_s)
        with self._state_lock:
            if found:
                if self._state is ServiceClientState.DISCONNECTED:
                    self._state = ServiceClientState.READY
                return True
            if self._state in (ServiceClientState.READY, ServiceClientState.DISCONNECTED):
                self._state = ServiceClientState.DISCONNECTED
            return False

    def get_ready(self) -> None:
        """Forget the last reply so a new call can be sent.

        A reply still in flight is ignored when it arrives.
        DISCONNECTED stays DISCONNECTED. call() looks once and does not wait.
        """
        with self._state_lock:
            self._generation += 1
            self._accepted = False
            self._failure_reason = ''
            if self._state is not ServiceClientState.DISCONNECTED:
                self._state = ServiceClientState.READY

    def call(self, params: dict, task_uuid: str = '') -> bool:
        """Send params as the JSON object the service reads.

        False when a call is already out or a reply has not been taken (WAITING or ANSWERED),
        or when the server is not on the graph. A DISCONNECTED client looks for the server once, without waiting.
        """
        if not isinstance(params, dict):
            raise TypeError('params must be a dict, the JSON object the service reads.')
        # A params value that will not encode fails here, before the client leaves READY.
        request = BaseService.Request(task_uuid=task_uuid, params=json.dumps(params))
        if self.state is ServiceClientState.DISCONNECTED:
            self.server_alive(timeout_s=0.0)
        with self._state_lock:
            if self._state is not ServiceClientState.READY:
                return False
            self._generation += 1
            generation = self._generation
            self._accepted = False
            self._failure_reason = ''
            # WAITING before call_async, so a reply that arrives inside it is not overwritten.
            self._state = ServiceClientState.WAITING
            try:
                future = self._client.call_async(request)
            except Exception:
                self._state = ServiceClientState.READY
                raise
            future.add_done_callback(lambda done, gen=generation: self._on_reply(gen, done))
        return True

    def poll(self) -> ServiceReport:
        """The current reply. Same report until the state changes.

        A call that is out when the server leaves the graph ends as DISCONNECTED.
        A reply that arrives after that is ignored.
        """
        # Checked outside the lock. A reply that lands first is kept: the state is no longer WAITING.
        server_left = (
            self._state is ServiceClientState.WAITING
            and not self._client.service_is_ready()
        )
        with self._state_lock:
            if server_left and self._state is ServiceClientState.WAITING:
                self._generation += 1
                self._accepted = False
                self._failure_reason = ''
                self._state = ServiceClientState.DISCONNECTED
            return ServiceReport(self._state, self._accepted, self._failure_reason)

    def _on_reply(self, generation: int, future: Future) -> None:
        # Read the future before the lock. Its result does not touch client state.
        error = future.exception()
        response = None if error is not None else future.result()
        with self._state_lock:
            # get_ready() or a newer call() owns the state. This reply is for an older call.
            if generation != self._generation:
                return
            # A cancelled future comes back with no response. An exception keeps its own text.
            if error is not None:
                self._node.get_logger().error(f'Service call failed: {error}')
                self._accepted = False
                self._failure_reason = str(error)
            elif response is None:
                self._node.get_logger().error('Service call came back without a response.')
                self._accepted = False
                self._failure_reason = 'The service call came back without a response.'
            else:
                self._accepted = bool(response.accepted)
                self._failure_reason = response.failure_reason
            self._state = ServiceClientState.ANSWERED
