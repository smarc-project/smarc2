"""Every rejection string the parser can hand back, and what a parsed TST looks like."""

from waraps_officer.commands import (
    CallService,
    Conc,
    Leaf,
    Mission,
    Ping,
    QueryTask,
    Rejection,
    Seq,
    SignalTask,
    SignalUnit,
    StartTask,
    leaves,
    parse_exec_command,
    parse_json_object,
    parse_service_command,
    parse_tst,
)


def test_ping_query_and_signals():
    assert parse_exec_command({'command': 'ping', 'com-uuid': 'c'}) == Ping('c')
    assert parse_exec_command({'command': 'query-task', 'com-uuid': 'c', 'task-uuid': 't'}) == QueryTask('c', 't')
    assert parse_exec_command({'command': 'signal-task', 'com-uuid': 'c', 'task-uuid': 't', 'signal': '$pause'}) == SignalTask('c', 't', '$pause')
    assert parse_exec_command({'command': 'signal-unit', 'com-uuid': 'c', 'signal': '$abort'}) == SignalUnit('c', '$abort')


def test_exec_rejections():
    assert parse_exec_command({}).reason == "missing 'command' key"
    assert parse_exec_command({'command': 'nope', 'com-uuid': 'c'}).reason == 'unknown command: nope'
    needs = "start-task needs 'task-uuid' and a 'task' with a 'name'"
    assert parse_exec_command({'command': 'start-task', 'com-uuid': 'c'}).reason == needs
    assert parse_exec_command({'command': 'start-task', 'com-uuid': 'c', 'task': {'name': 'wait'}}).reason == needs
    missing = parse_exec_command({'command': 'start-task', 'com-uuid': 'c', 'task-uuid': 't',
                                   'task': {'name': 'custom-task', 'params': {}}})
    assert missing == Rejection('c', 't', "custom-task missing 'action-name' in params")
    assert parse_exec_command({'command': 'signal-task', 'com-uuid': 'c'}).reason == "missing 'task-uuid'"
    assert parse_exec_command({'command': 'signal-task', 'com-uuid': 'c', 'task-uuid': 't', 'signal': '$nope'}).reason == 'invalid signal'
    assert parse_exec_command({'command': 'query-task', 'com-uuid': 'c'}).reason == "missing 'task-uuid'"
    assert parse_exec_command({'command': 'signal-unit', 'com-uuid': 'c', 'signal': '$nope'}).reason == 'invalid signal'
    assert parse_exec_command({'command': 'signal-unit', 'com-uuid': 'c', 'signal': '$cancel_abort'}).reason == 'invalid signal'


def test_start_task_resolves_custom_task_and_keeps_its_params():
    started = parse_exec_command({
        'command': 'start-task', 'com-uuid': 'c', 'task-uuid': 't',
        'task': {'name': 'custom-task', 'description': 'look', 'params': {'action-name': 'move-to', 'timeout': 12}},
    })
    assert started == StartTask('c', 't', 'move-to', {'action-name': 'move-to', 'timeout': 12}, 'look')


def test_tst_flat_seq_merges_common_params_and_rejects_the_rest():
    mission = parse_tst({
        'command': 'start-tst', 'com-uuid': 'c',
        'tst': {
            'name': 'seq', 'tst-uuid': 'm',
            'common-params': {'rpm': 300},
            'children': [
                {'name': 'custom-task', 'task-uuid': 'a', 'params': {'action-name': 'move-to', 'rpm': 100}},
                {'name': 'wait', 'task-uuid': 'b'},
            ],
        },
    })
    assert isinstance(mission, Mission)
    assert isinstance(mission.root, Seq)
    assert mission.timeout_s == 1800.0
    assert mission.root.children[0].name == 'move-to'
    assert mission.root.children[0].params['rpm'] == 100   # the leaf wins over common-params
    assert mission.root.children[1].params == {'rpm': 300}

    assert parse_tst({'command': 'start-tst', 'com-uuid': 'c'}).reason == "missing 'tst'"
    malformed = parse_tst({'command': 'start-tst', 'com-uuid': 'c', 'tst': {'name': 'seq', 'tst-uuid': 'm', 'children': [{}]}})
    assert malformed == Rejection('c', 'm', 'malformed task in mission')
    bad_timeout = {'command': 'start-tst', 'com-uuid': 'c', 'tst': {'name': 'seq', 'params': {'timeout': 'soon'}, 'children': []}}
    assert parse_tst(bad_timeout).reason == 'mission timeout should be a number of seconds'


def test_a_bad_leaf_deep_in_a_mission_rejects_it_with_the_commands_com_uuid_and_tst_uuid():
    bad_leaf = {'name': 'custom-task', 'task-uuid': 'x', 'params': {}}
    rejected = parse_tst({
        'command': 'start-tst',
        'com-uuid': 'c',
        'tst': {'name': 'seq', 'tst-uuid': 'm', 'children': [{'name': 'conc', 'children': [bad_leaf]}]},
    })
    assert rejected == Rejection('c', 'm', "custom-task missing 'action-name' in params")


def test_leaves_walks_the_tree_in_order():
    a = Leaf('a', 'wait', {}, '')
    b = Leaf('b', 'wait', {}, '')
    c = Leaf('c', 'wait', {}, '')
    tree = Seq((a, Conc((b, c), stop_on_first=False)))
    assert list(leaves(tree)) == [a, b, c]


def test_a_tst_with_an_empty_seq_or_conc_anywhere_is_refused():
    def mission(tst):
        return parse_tst({'command': 'start-tst', 'com-uuid': 'c', 'tst': tst})

    wait = {'name': 'wait', 'task-uuid': 'x'}
    for tst in (
        {'name': 'conc', 'children': []},
        {'name': 'seq', 'children': [{'name': 'conc', 'children': []}, wait]},
        {'name': 'seq', 'children': [wait, {'name': 'seq', 'children': [{'name': 'conc', 'children': []}]}]},
        {'name': 'conc', 'params': {'stop-on-first': True}, 'children': [{'name': 'seq', 'children': []}, wait]},
    ):
        assert mission(tst) == Rejection('c', '', 'empty seq or conc in mission')


def test_a_service_command_is_a_start_tasks_shape_and_sends_its_params():
    called = parse_service_command({
        'com-uuid': 'c', 'task-uuid': 't',
        'task': {'name': 'fence-keeper', 'agents': ['/sam0'], 'params': {'on': True}},
    })
    assert called == CallService('c', 't', 'fence-keeper', {'on': True})
    no_params = parse_service_command({'com-uuid': 'c', 'task-uuid': 't', 'task': {'name': 'fence-keeper'}})
    assert no_params == CallService('c', 't', 'fence-keeper', {})


def test_service_command_rejections_carry_its_uuids():
    needs = "a service command needs 'task-uuid' and a 'task' with a 'name'"
    assert parse_service_command({}) == Rejection('', '', needs)
    assert parse_service_command({'com-uuid': 'c', 'task': {'name': 'x'}}) == Rejection('c', '', needs)
    assert parse_service_command({'com-uuid': 'c', 'task-uuid': 't', 'task': {}}) == Rejection('c', 't', needs)
    assert parse_service_command({'com-uuid': 'c', 'task-uuid': 't', 'task': 'x'}) == Rejection('c', 't', needs)
    not_an_object = "a service command's 'params' must be a JSON object"
    for params in ('on', ['on'], None):
        command = {'com-uuid': 'c', 'task-uuid': 't', 'task': {'name': 'x', 'params': params}}
        assert parse_service_command(command) == Rejection('c', 't', not_an_object)


def test_parse_json_object_is_empty_for_anything_but_an_object():
    assert parse_json_object('{"a": 1}') == {'a': 1}
    assert parse_json_object('[1]') == {}
    assert parse_json_object('nope') == {}
    assert parse_json_object(None) == {}
