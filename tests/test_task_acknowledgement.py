import pytest
from task_ledger import TaskLedger


@pytest.mark.parametrize('status',['failed','cancelled'])
def test_confirmation_archives_failure_without_marking_it_achieved(tmp_path,status):
    ledger=TaskLedger(tmp_path/'ledger.db')
    task=ledger.create_task(project='test',document_name='project.powan',agent_id='n',agent_name='worker',instruction='try',status=status)
    updated,changed=ledger.acknowledge_terminal_task(task['taskId'],actor_label='user')
    assert changed
    assert updated['status']==status
    assert not updated['userAchieved']
    assert updated['userAcknowledged']
    assert updated['archivedAt']
    again,changed=ledger.acknowledge_terminal_task(task['taskId'],actor_label='user')
    assert not changed
    assert again['userAcknowledgedAt']==updated['userAcknowledgedAt']
    restored,changed=ledger.restore_task(task['taskId'],actor_label='user')
    assert changed
    assert restored['status']==status
    assert restored['archivedAt'] is None


def test_running_work_cannot_be_acknowledged_away(tmp_path):
    ledger=TaskLedger(tmp_path/'ledger.db')
    task=ledger.create_task(project='test',document_name='project.powan',agent_id='n',agent_name='worker',instruction='try',status='running')
    with pytest.raises(ValueError):
        ledger.acknowledge_terminal_task(task['taskId'],actor_label='user')
