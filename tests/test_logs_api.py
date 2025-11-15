import os
import json
import tempfile
import unittest
from datetime import datetime, timedelta

from wp.api_server import app
from wp.log_repository import LogRepository
from wp.core_service import CoreService


class LogsAPITestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.api_key = os.getenv('API_SECRET_KEY', 'test_api_key')

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, 'logs_test.db')
        
        # 使用临时数据库创建测试repo
        self.test_repo = LogRepository(db_path=self.db_path)
        
        # 替换全局 log_repository 并配置服务
        import wp.api_server as api_module
        self.api_module = api_module
        self.original_repo = api_module.log_repository
        self.original_services = dict(api_module.services)
        self.original_accounts = dict(api_module.accounts)
        self.original_api_key = api_module.api_secret_key

        api_module.log_repository = self.test_repo
        api_module.services.clear()
        api_module.accounts.clear()
        api_module.api_secret_key = self.api_key

        service_main = CoreService(cookie='dummy', config={}, account='main', log_repository=self.test_repo)
        service_main.adapter = object()
        api_module.services['main'] = service_main
        api_module.accounts['main'] = 'dummy'

        service_backup = CoreService(cookie='dummy', config={}, account='backup', log_repository=self.test_repo)
        service_backup.adapter = object()
        api_module.services['backup'] = service_backup
        api_module.accounts['backup'] = 'dummy'
        
        app.config['TESTING'] = True
        self.client = app.test_client()
        self.headers = {'X-API-Key': self.api_key}
        
        self._insert_sample_logs()

    def tearDown(self):
        self.api_module.log_repository = self.original_repo
        self.api_module.services.clear()
        self.api_module.services.update(self.original_services)
        self.api_module.accounts.clear()
        self.api_module.accounts.update(self.original_accounts)
        self.api_module.api_secret_key = self.original_api_key
        self.test_repo.close()
        self.temp_dir.cleanup()

    def _insert_sample_logs(self):
        now = datetime.utcnow()
        samples = [
            {
                'message': '登录成功',
                'level': 'SUCCESS',
                'source': 'core_service',
                'account': 'main',
                'operation_type': 'login',
                'timestamp': (now - timedelta(minutes=30)).isoformat(timespec='seconds')
            },
            {
                'message': '转存任务开始',
                'level': 'INFO',
                'source': 'core_service',
                'account': 'main',
                'operation_type': 'transfer',
                'context': {'task_count': 10},
                'timestamp': (now - timedelta(minutes=20)).isoformat(timespec='seconds')
            },
            {
                'message': '转存失败 (错误码: -1)',
                'level': 'ERROR',
                'source': 'transfer_worker',
                'account': 'main',
                'operation_type': 'transfer',
                'context': {'errno': -1, 'link': 'https://pan.baidu.com/s/xxx'},
                'timestamp': (now - timedelta(minutes=15)).isoformat(timespec='seconds')
            },
            {
                'message': '分享任务完成',
                'level': 'SUCCESS',
                'source': 'share_worker',
                'account': 'backup',
                'operation_type': 'share',
                'context': {'share_link': 'https://pan.baidu.com/s/yyy'},
                'timestamp': (now - timedelta(minutes=5)).isoformat(timespec='seconds')
            },
        ]
        
        for entry in samples:
            self.test_repo.insert(**entry)

    def test_query_logs(self):
        # 测试基本查询
        response = self.client.get(
            '/api/logs/query?account=main',
            headers=self.headers
        )
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.data)
        self.assertTrue(data['success'])
        self.assertGreater(len(data['data']['logs']), 0)
        self.assertIn('pagination', data['data'])
        self.assertIn('stats', data['data'])

    def test_filter_by_level(self):
        # 过滤错误级别
        response = self.client.get(
            '/api/logs/query?level=ERROR&account=main',
            headers=self.headers
        )
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.data)
        self.assertTrue(data['success'])
        self.assertIn('ERROR', data['data']['stats']['level_counts'])
        self.assertEqual(data['data']['stats']['level_counts']['ERROR'], 1)
        for log in data['data']['logs']:
            self.assertEqual(log['level'], 'ERROR')

    def test_filter_by_operation_type(self):
        # 过滤转存操作
        response = self.client.get(
            '/api/logs/query?operation_type=transfer&account=main',
            headers=self.headers
        )
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.data)
        self.assertTrue(data['success'])
        for log in data['data']['logs']:
            self.assertEqual(log['operation_type'], 'transfer')

    def test_keyword_search(self):
        # 关键词搜索
        response = self.client.get(
            '/api/logs/query?keyword=失败&account=main',
            headers=self.headers
        )
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.data)
        self.assertTrue(data['success'])
        self.assertGreater(data['data']['pagination']['total'], 0)
        self.assertIn('失败', data['data']['logs'][0]['message'])

    def test_pagination(self):
        # 分页查询
        response = self.client.get(
            '/api/logs/query?page=1&page_size=2&account=main',
            headers=self.headers
        )
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.data)
        self.assertTrue(data['success'])
        self.assertLessEqual(len(data['data']['logs']), 2)
        self.assertEqual(data['data']['pagination']['page'], 1)

    def test_tail_mode(self):
        # 获取初始日志
        response = self.client.get(
            '/api/logs/query?page_size=2&account=main',
            headers=self.headers
        )
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.data)
        tail_token = data['data']['tail']['next_token']

        # 插入新日志
        self.test_repo.insert(
            message='新增日志',
            level='INFO',
            source='core_service',
            account='main',
            operation_type='test'
        )

        # 使用 tail_token 获取增量日志
        response2 = self.client.get(
            f'/api/logs/query?tail_token={tail_token}&account=main',
            headers=self.headers
        )
        self.assertEqual(response2.status_code, 200)
        data2 = json.loads(response2.data)
        self.assertTrue(data2['success'])
        if len(data2['data']['logs']) > 0:
            self.assertEqual(data2['data']['logs'][0]['message'], '新增日志')

    def test_export_json(self):
        # 导出JSON
        response = self.client.get(
            '/api/logs/export?format=json&account=main',
            headers=self.headers
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn('application/json', response.headers['Content-Type'])
        data = json.loads(response.data)
        self.assertIsInstance(data, list)
        self.assertGreater(len(data), 0)

    def test_export_csv(self):
        # 导出CSV
        response = self.client.get(
            '/api/logs/export?format=csv&operation_type=transfer&account=main',
            headers=self.headers
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn('text/csv', response.headers['Content-Type'])
        csv_text = response.data.decode('utf-8')
        self.assertIn('id,timestamp', csv_text)
        self.assertIn('transfer', csv_text)

    def test_stats(self):
        # 获取统计信息
        response = self.client.get(
            '/api/logs/stats?account=main',
            headers=self.headers
        )
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.data)
        self.assertTrue(data['success'])
        self.assertIn('total', data['data'])
        self.assertIn('by_level', data['data'])
        self.assertIn('by_operation', data['data'])
        self.assertGreater(data['data']['total'], 0)

    def test_auth_required(self):
        # 测试没有API Key时被拒绝
        response = self.client.get('/api/logs/query')
        self.assertEqual(response.status_code, 401)

    def test_multiple_levels_filter(self):
        # 测试多个级别过滤 (逗号分隔)
        response = self.client.get(
            '/api/logs/query?level=INFO,SUCCESS&account=main',
            headers=self.headers
        )
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.data)
        self.assertTrue(data['success'])
        for log in data['data']['logs']:
            self.assertIn(log['level'], ['INFO', 'SUCCESS'])


if __name__ == '__main__':
    unittest.main()
