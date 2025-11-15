import os
import tempfile
import unittest
from datetime import datetime, timedelta

from wp.log_repository import LogRepository


class LogRepositoryTestCase(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, 'logs.db')
        self.repo = LogRepository(db_path=self.db_path)

    def tearDown(self):
        self.repo.close()
        self.temp_dir.cleanup()

    def insert_sample_logs(self):
        now = datetime.utcnow()
        entries = [
            {
                'message': '转存任务开始',
                'level': 'INFO',
                'source': 'core_service',
                'account': 'main',
                'operation_type': 'transfer',
                'context': {'task_id': 1},
                'timestamp': (now - timedelta(minutes=10)).isoformat(timespec='seconds')
            },
            {
                'message': '转存失败 (错误码: -1)',
                'level': 'ERROR',
                'source': 'transfer_worker',
                'account': 'main',
                'operation_type': 'transfer',
                'context': {'task_id': 1, 'errno': -1},
                'timestamp': (now - timedelta(minutes=9)).isoformat(timespec='seconds')
            },
            {
                'message': '分享任务完成',
                'level': 'SUCCESS',
                'source': 'core_service',
                'account': 'main',
                'operation_type': 'share',
                'context': {'task_id': 2},
                'timestamp': (now - timedelta(minutes=5)).isoformat(timespec='seconds')
            },
            {
                'message': '递归遍历完成',
                'level': 'INFO',
                'source': 'core_service',
                'account': 'backup',
                'operation_type': 'recursive',
                'context': {'path': '/data'},
                'timestamp': now.isoformat(timespec='seconds')
            },
        ]

        for entry in entries:
            self.repo.insert(**entry)

        return entries

    def test_insert_and_query_logs(self):
        self.insert_sample_logs()

        # 查询全部日志
        logs, total, level_counts, _, _ = self.repo.query()
        self.assertEqual(total, 4)
        self.assertEqual(len(logs), 4)
        self.assertEqual(level_counts['INFO'], 2)
        self.assertEqual(level_counts['ERROR'], 1)
        self.assertEqual(level_counts['SUCCESS'], 1)

        # 过滤账户
        logs_main, total_main, _, _, _ = self.repo.query(account='main')
        self.assertEqual(total_main, 3)
        self.assertTrue(all(log['account'] == 'main' for log in logs_main))

        # 过滤操作类型
        logs_share, total_share, _, _, _ = self.repo.query(operation_type='share')
        self.assertEqual(total_share, 1)
        self.assertEqual(logs_share[0]['operation_type'], 'share')

        # 关键词搜索
        logs_fail, total_fail, _, _, _ = self.repo.query(keyword='失败')
        self.assertEqual(total_fail, 1)
        self.assertIn('失败', logs_fail[0]['message'])

    def test_pagination_and_tail(self):
        entries = self.insert_sample_logs()

        # 分页查询
        page_size = 2
        page1, total, _, next_token, has_more = self.repo.query(page=1, page_size=page_size)
        page2, _, _, _, _ = self.repo.query(page=2, page_size=page_size)

        self.assertEqual(total, 4)
        self.assertEqual(len(page1), page_size)
        self.assertEqual(len(page2), page_size)
        self.assertTrue(has_more)

        # 尾部模式
        last_id = page2[-1]['id']
        new_entry = self.repo.insert(
            message='追加日志',
            level='INFO',
            source='core_service',
            account='main',
            operation_type='transfer',
            context={'seq': 5}
        )
        tail_logs, total_tail, _, tail_next, tail_has_more = self.repo.query(tail_token=last_id)
        self.assertEqual(total_tail, 1)
        self.assertEqual(len(tail_logs), 1)
        self.assertEqual(tail_logs[0]['id'], new_entry['id'])
        self.assertFalse(tail_has_more)
        self.assertEqual(tail_next, new_entry['id'])

    def test_export(self):
        self.insert_sample_logs()

        json_data = self.repo.export_json(account='main')
        self.assertIn('转存任务开始', json_data)
        self.assertNotIn('backup', json_data)

        csv_data = self.repo.export_csv(account='main')
        self.assertIn('transfer', csv_data)
        self.assertNotIn('recursive', csv_data)

    def test_prune(self):
        past_time = datetime.utcnow() - timedelta(days=10)
        self.repo.insert(
            message='旧日志',
            level='INFO',
            source='core_service',
            account='main',
            timestamp=past_time.isoformat(timespec='seconds')
        )
        self.repo.insert(
            message='新日志',
            level='INFO',
            source='core_service',
            account='main'
        )

        deleted = self.repo.prune(days=7)
        self.assertEqual(deleted, 1)

        logs, total, _, _, _ = self.repo.query()
        self.assertEqual(total, 1)
        self.assertIn('新日志', logs[0]['message'])


if __name__ == '__main__':
    unittest.main()
