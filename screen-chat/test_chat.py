"""Local tests. No desktop input, screen captures or network."""
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest import mock

import backend
import pilot_bridge as bridge


class BackendTests(unittest.TestCase):
    def test_guided_prompt(self):
        guide=backend.prompt([], 'Где карта?', False, 'HDMI-A-1')
        self.assertIn('highlight',guide)
        self.assertIn('HDMI-A-1',guide)
        self.assertIn('video_frames',guide)
        self.assertNotIn('highlight',backend.prompt([], 'Где карта?', True))

    def test_recent(self):
        args = backend.prompt([(str(n),'ответ') for n in range(20)], 'тест', False)
        data = json.loads(args.splitlines()[-1])
        self.assertEqual(len(data['история_вопрос_ответ']),8)
        self.assertEqual(data['история_вопрос_ответ'][0][0],'12')
        self.assertFalse(data['кадр'])

    def test_request(self):
        with tempfile.TemporaryDirectory() as d:
            cli = Path(d)/'fake'
            cli.write_text("""#!/usr/bin/python
import sys, time, json, pathlib
p = json.loads(sys.stdin.read().splitlines()[-1])
assert '--ephemeral' in sys.argv and '--ignore-user-config' in sys.argv
assert sys.argv[sys.argv.index('--model')+1]=='gpt-6-luna'
assert 'model_reasoning_effort="low"' in sys.argv
assert not any('mcp_servers' in a for a in sys.argv)
if p['вопрос']=='wait': time.sleep(8)
if p['кадр']: assert pathlib.Path(sys.argv[sys.argv.index('-i')+1]).read_bytes()==b'jpeg'
pathlib.Path(sys.argv[sys.argv.index('-o')+1]).write_text(p['вопрос'])
""")
            cli.chmod(0o700)
            e = threading.Event()
            with mock.patch.dict(backend.os.environ,XDG_RUNTIME_DIR=d), mock.patch.object(backend,'PAUSE',Path(d)/'pause'):
                self.assertEqual(backend.answer([],'Привет',b'jpeg',e,cli),'Привет')
                threading.Timer(.15,e.set).start()
                self.assertEqual(backend.answer([],'wait',None,e,cli),'')
                self.assertEqual(backend.answer([],'skip',None,e,cli),'')

    def test_stale(self):
        with mock.patch.object(bridge.video,'request',return_value=({'age_ms':510,'output':'a'},[])):
            self.assertRaises(RuntimeError,backend.pilot_output)
            self.assertRaises(RuntimeError,backend.frame)


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.meta={'output':'right','rect':[100,0,100,100],'age_ms':30}
        self.monitor={'x':100,'y':0,'width':100,'height':100,'name':'right','focused':True}
        self.enabled=self.enterContext(mock.patch.object(bridge.video,'ensure_enabled'))
        self.enterContext(mock.patch.object(bridge.video,'request',return_value=(self.meta,[])))
        self.enterContext(mock.patch.object(bridge.desktop,'monitors',return_value=[self.monitor]))
        self.pointer=self.enterContext(mock.patch.object(bridge.desktop,'cursor_pos',return_value=(110,50)))
        self.info=self.enterContext(mock.patch.object(bridge.desktop,'info',return_value={'address':'abc'}))
        self.dispatch=mock.Mock(return_value={'isError':False})
        self.permit=mock.Mock()
        self.session=bridge.Session('right',self.permit,self.dispatch)

    def call(self,name,**kw):
        return self.session.call('tools/call',dict(name=name,arguments=kw))['isError']

    def observe(self):
        self.assertFalse(self.call('video_frames'))

    def test_observe_first(self):
        self.assertTrue(self.call('computer',actions=[dict(action='click',x=110,y=50)]))
        self.dispatch.assert_not_called()

    def test_input(self):
        self.observe()
        self.assertFalse(self.call('computer',actions=[dict(action='hotkey',keys=['SPACE'])]))
        args=self.dispatch.call_args.args[1]['arguments']
        self.assertEqual(args['expected_window'],'abc')
        self.assertEqual(args['capture'],'video')

    def test_wrong_window(self):
        self.observe()
        self.info.return_value={'address':'def'}
        self.assertTrue(self.call('computer',actions=[dict(action='type',text='a')]))

    def test_off_screen(self):
        self.observe()
        self.assertTrue(self.call('computer',actions=[dict(action='click',x=90,y=0)]))

    def test_changed_output(self):
        self.observe()
        self.meta['output']='left'
        self.assertTrue(self.call('video_frames'))

    def test_paused(self):
        self.enabled.side_effect=RuntimeError('paused')
        self.assertTrue(self.call('video_frames'))
        self.dispatch.assert_not_called()

    def test_manual_control(self):
        self.observe()
        self.pointer.return_value=(124,27)
        self.assertTrue(self.call('computer',actions=[dict(action='move',x=110,y=50)]))
        self.assertTrue(self.call('video_frames'))

    def test_stop(self):
        self.observe()
        self.permit.is_file.return_value=False
        self.assertTrue(self.call('highlight',x=110,y=50))
        self.assertEqual(self.dispatch.call_count,1)

    def test_launch(self):
        self.observe()
        self.assertFalse(self.call('computer',actions=[dict(action='hotkey',keys=['SUPER','B']),
                                                       dict(action='wait_window',app_class='google-chrome')]))
        self.assertNotIn('expected_window',self.dispatch.call_args.args[1]['arguments'])

    def test_marker(self):
        with tempfile.TemporaryDirectory() as d:
            self.session.permit=Path(d)/'running'
            self.session.permit.touch()
            self.observe()
            self.assertFalse(self.call('highlight',x=140,y=30,label='Карта'))
            self.assertEqual(self.dispatch.call_args.args[1]['arguments']['duration_ms'],9000)
            mark=self.session.permit.with_suffix('.point')
            self.assertEqual(json.loads(mark.read_text())['label'],'Карта')
            self.assertFalse(self.call('computer',actions=[dict(action='move',x=140,y=32)]))
            self.assertFalse(mark.exists())

    def test_no_screenshot(self):
        self.observe()
        self.assertTrue(self.call('screenshot'))
        self.assertEqual(self.dispatch.call_count,1)


class PlacementTests(unittest.TestCase):
    def test_positions(self):
        import placement
        screen=mock.Mock(width=1920,height=1080)
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'state.json'
            self.assertEqual(placement.position('hdmi',screen,420,p),(750,48))
            placement.store('hdmi',(600,75),p)
            placement.store('laptop',(4,50),p)
            self.assertEqual(placement.position('hdmi',screen,420,p),(600,75))
            self.assertEqual(placement.clamp(2300,-100,420,60,screen),(1500,0))
            p.write_text('not json')
            self.assertEqual(placement.position('hdmi',screen,420,p),(750,48))


class StreamingTests(unittest.TestCase):
    def test_connection(self):
        import quick
        import os
        with tempfile.TemporaryDirectory() as d:
            fake=Path(d)/'cli'
            fake.write_text("""#!/usr/bin/python
import json, sys
for line in sys.stdin:
    req=json.loads(line)
    method=req['method']
    if method=='initialize':
        print(json.dumps(dict(id=1,result={})),flush=True)
    if method=='thread/start':
        p=req['params']
        assert p['ephemeral'] and p['model']=='gpt-6-luna' and p['sandbox']=='read-only'
        print(json.dumps(dict(id=2,result=dict(thread=dict(id='test')))),flush=True)
    if method=='turn/start':
        assert req['params']['effort']=='low'
        for method,params in [('item/agentMessage/delta',dict(delta='Hi',itemId='m')),
                              ('item/completed',dict(item=dict(type='agentMessage',text='Hi!'))),
                              ('turn/completed',dict(turn=dict(status='completed')))]:
            print(json.dumps(dict(method=method,params=dict(threadId='test',**params))),flush=True)
""")
            fake.chmod(0o700)
            with mock.patch.dict(os.environ,XDG_RUNTIME_DIR=d), mock.patch.object(quick,'command',return_value=[str(fake)]):
                c=quick.Connection()
                parts=[]
                try:
                    self.assertEqual(c.ask([],'Hi',None,threading.Event(),parts.append),'Hi!')
                    self.assertEqual(parts,['Hi','Hi!'])
                finally:
                    c.close()
                self.assertFalse(Path(c.tmp.name).exists())


class GuideTests(unittest.TestCase):
    def test_detect(self):
        import guide
        for q in ['Где в Геншине находится алтарь?', 'покажи карту', 'как открыть инвентарь?', 'where is settings']:
            self.assertTrue(guide.VISUAL.search(q))
        self.assertFalse(guide.VISUAL.search('Сколько будет дважды два?'))

    def test_coordinates(self):
        import guide
        rect=[1920,0,1920,1080]
        self.assertEqual(guide.global_point(rect,0,0),(1920,0))
        self.assertEqual(guide.global_point(rect,1000,1000),(3839,1079))
        self.assertIsNone(guide.global_point(rect,-1,12))
        self.assertIsNone(guide.global_point(rect,15,1001))

    def test_marker_guard(self):
        import guide
        import overlay
        meta=dict(rect=[1920,0,1920,1080],output='right',age_ms=30)
        msg=json.dumps(dict(x=500,y=500,visible=True,label='Карта',answer='Вот карта'))
        with tempfile.TemporaryDirectory() as d, mock.patch.object(bridge.video,'request',return_value=(meta,[])), \
             mock.patch.object(bridge.desktop,'info',return_value=dict(address='game')), \
             mock.patch.object(backend,'PAUSE',Path(d)/'pause'), mock.patch.object(overlay,'show') as show:
            permit=Path(d)/'running'
            self.assertEqual(guide.finish(msg,(meta,'other'),permit),'Вот карта')
            show.assert_not_called()
            self.assertEqual(guide.finish(msg,(meta,'game'),permit),'Вот карта')
            show.assert_called_once_with(2880,540,'Карта',9000,origin=[1920,0],output='right')
