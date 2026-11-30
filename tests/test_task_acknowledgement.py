import pytest
from task_ledger import TaskLedger


@pytest.mark.parametrize('status',['failed','cancelled'])
def test_confirmation_archives_failure_without_marking_it_achieved(tmp_path,status):
    ledger=TaskLedger(tmp_path/'ledger.db')
    task=ledger.create_task(project='test',document_name='project.powan',agent_id='n',agent_name='worker',instruction='try',status=status)
    ledger.sync_report(task['taskId'], report_text='stopped', error_text='', report_status=status, completed_at=ledger.now())
    updated,changed=ledger.acknowledge_terminal_task(task['taskId'],actor_label='user')
    assert changed
    assert updated['status']==status
    assert not updated['userAchieved']
    assert updated['userAcknowledged']
    assert updated['archivedAt']
    report = ledger.list_reports(read_state='all')[0]
    if status == 'cancelled':
        assert report['userReportRead']
        assert not report['codexReportRead']
    else:
        assert not report['reportUnreadEligible']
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


def test_existing_confirmation_repairs_only_the_confirmed_report_revision(tmp_path):
    path = tmp_path / 'ledger.db'
    ledger = TaskLedger(path)
    task = ledger.create_task(project='test', document_name='project.powan', agent_id='n', agent_name='worker', instruction='try', status='cancelled')
    ledger.sync_report(task['taskId'], report_text='old result', error_text='', report_status='cancelled', completed_at=ledger.now())
    ledger.acknowledge_terminal_task(task['taskId'], actor_label='user')
    with ledger.connect() as connection:
        connection.execute("DELETE FROM delegated_task_report_receipts WHERE reader_kind = 'user'")
    repaired = TaskLedger(path)
    assert repaired.list_reports(read_state='all')[0]['userReportRead']
    repaired.sync_report(task['taskId'], report_text='new result', error_text='', report_status='cancelled', completed_at=repaired.now())
    with repaired.connect() as connection:
        connection.execute("UPDATE delegated_task_reports SET updated_at = '2099-01-01' WHERE task_id = ?", (task['taskId'],))
    assert not TaskLedger(path).list_reports(read_state='all')[0]['userReportRead']
