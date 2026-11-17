"""Offline tests: external modules and send_email are never imported or invoked."""
import ast
import os
import types
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch
import yaml

ROOT = Path(__file__).resolve().parents[1]

def functions_only(path):
    tree = ast.parse(path.read_text())
    tree.body = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.Import, ast.ImportFrom)) and not isinstance(n, ast.ImportFrom) or isinstance(n, ast.ImportFrom) and n.module in ('__future__', 'datetime', 'typing')]
    return compile(tree, str(path), 'exec')

class DeliverySafety(unittest.TestCase):
    def setUp(self):
        self.m = {}
        exec(functions_only(ROOT / 'src/main.py'), self.m)
        self.mon = {}
        exec(functions_only(ROOT / 'src/monitor.py'), self.mon)
        self.logs = []
        self.mon['load_logs'] = lambda: self.logs
        now = datetime(2026,11,18,6,0,tzinfo=timezone.utc)
        names = ('load_environment ensure_data_files collect_sources flatten_sources classify_items select_balanced dedupe_items dedupe_current_batch mark_seen build_brief_payload write_brief_json build_subject render_email write_preview send_email build_kr_market_overview build_kr_news build_us_market_overview build_china_ai50_dashboard build_cn_leaders_overview build_capital_flow_module build_technical_signals build_event_calendar build_report translate_items_to_chinese').split()
        for name in names: self.m[name] = Mock(return_value={})
        self.m.update(CONFIG_DIR=Path('/nonexistent'), load_yaml=lambda p: {}, env_int=lambda n,d:d, now_in_timezone=lambda z:now, sanitize_error=str, append_run_log=self.logs.append, sent_on=self.mon['sent_on'])
        self.m['collect_sources'].return_value=([],[])
        self.m['dedupe_items'].return_value=([],0)
        self.m['dedupe_current_batch'].return_value=([],0)
        self.m['select_balanced'].return_value=[]
        self.m['translate_items_to_chinese'].return_value=[]
        self.m['render_email'].return_value=('<html/>','test')
        self.args=types.SimpleNamespace(health_check=False,alert='',dry_run=False,send_test=False,force_refresh=False,skip_llm=True,brief_json='')
        self.m['parse_args']=lambda:self.args
        self.env=patch.dict(os.environ, {'WORKBENCH_DOCS_DIR':''});self.env.start();self.addCleanup(self.env.stop)
    def test_success_skips_before_collection(self):
        self.logs.append({'run_date':'2026-11-18','email_sent':True,'dry_run':False})
        self.assertEqual(self.m['main'](),0)
        self.m['send_email'].assert_not_called();self.m['collect_sources'].assert_not_called()
    def test_dry_run_never_sends_or_marks_seen(self):
        self.args.dry_run=True
        self.assertEqual(self.m['main'](),0)
        self.m['send_email'].assert_not_called();self.m['mark_seen'].assert_not_called()
        self.assertFalse(self.mon['sent_on']('2026-11-18'))
    def test_mocked_send_then_retry_is_noop(self):
        self.assertEqual(self.m['main'](),0)
        self.assertEqual(self.m['main'](),0)
        self.m['send_email'].assert_called_once()
    def test_mocked_failure_is_retryable(self):
        self.m['send_email'].side_effect=RuntimeError('mock failure before delivery')
        self.assertEqual(self.m['main'](),1)
        self.assertFalse(self.mon['sent_on']('2026-11-18'))
        self.m['send_email'].side_effect=None
        self.assertEqual(self.m['main'](),0)
        self.assertTrue(self.mon['sent_on']('2026-11-18'))
    def test_workflow_filters_and_lock(self):
        # BaseLoader keeps YAML 1.2's `on` literal rather than YAML 1.1 bool.
        wf=yaml.load((ROOT/'.github/workflows/daily-ai-news.yml').read_text(),Loader=yaml.BaseLoader)
        self.assertEqual(wf['on']['push'],{'branches':['main'],'paths':['data/dispatch_request.json']})
        self.assertEqual(wf['concurrency'],{'group':'daily-ai-news-${{ github.ref }}','cancel-in-progress':'false'})
        steps=wf['jobs']['send-newsletter']['steps']
        self.assertEqual(steps[0]['with']['ref'],'${{ github.ref }}')
        run=next(s for s in steps if s['name']=='Run newsletter script')
        self.assertEqual(run['if'],"steps.trigger.outputs.allowed == 'true'")
        self.assertIn('else\n  python -m src.main\n',run['run'])
    def test_trigger_gate(self):
        import tempfile
        wf=yaml.load((ROOT/'.github/workflows/daily-ai-news.yml').read_text(),Loader=yaml.BaseLoader)
        script=next(s for s in wf['jobs']['send-newsletter']['steps'] if s['name']=='Validate independent trigger')['run']
        code=script.split("<<'PYTHON'\n",1)[1].rsplit('PYTHON',1)[0]
        import json
        from zoneinfo import ZoneInfo
        today=datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat()
        with tempfile.TemporaryDirectory() as tmp:
            previous=os.getcwd(); os.chdir(tmp)
            try:
                Path('data').mkdir()
                for event,request,allowed in [('push',{'report_date':today,'action':'send_if_missing'},True),('push',{'report_date':'2000-01-01','action':'send_if_missing'},False),('push',{'report_date':today,'action':'force_refresh'},False),('push',[],False),('schedule',{},True),('workflow_dispatch',{},True)]:
                    Path('data/dispatch_request.json').write_text(json.dumps(request))
                    Path('output').write_text('')
                    with patch.dict(os.environ,{'EVENT_NAME':event,'GITHUB_OUTPUT':'output'}):exec(code,{})
                    self.assertEqual(Path('output').read_text().strip(),f'allowed={str(allowed).lower()}')
            finally:os.chdir(previous)

if __name__=='__main__':unittest.main()
