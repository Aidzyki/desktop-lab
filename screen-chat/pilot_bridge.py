"""Adapter to the installed Screen Pilot. Expose only its live video and guarded input."""
from pathlib import Path
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'screen-mcp'))
import server as pilot
import desktop
import video

NAMES=('video_frames','computer','highlight')

class Session:
    def __init__(self, output, permit, dispatch):
        self.output=output
        self.permit=permit
        self.dispatch=dispatch
        self.seen=False
        self.rect=None
        self.cursor=None
        self.window=None
        self.ended=False
        self.remaining=24

    def check_permit(self):
        if self.ended or not self.permit.is_file():
            raise RuntimeError('Сеанс остановлен.')
    def check(self):
        self.check_permit()
        video.ensure_enabled()
        meta=video.request()[0]
        pilot.check_stream(meta,desktop.monitors())
        if meta['output']!=self.output or self.rect and self.rect!=meta['rect']:
            raise RuntimeError('Источник Screen Pilot изменён.')
        self.rect=meta['rect']
        if self.cursor is not None:
            desktop.check_pointer(self.cursor)

    def validate(self,name,args):
        if name=='video_frames':
            return
        if not self.seen:
            raise RuntimeError('Сначала получи video_frames.')
        if name=='highlight':
            args['duration_ms']=9000
            if not desktop.contains(self.rect,args['x'],args['y']):
                raise RuntimeError('Вне видео.')
            return
        if name!='computer':
            raise RuntimeError('Нет такого инструмента.')
        args['capture']='video'
        steps=args.get('actions',[])
        if len(steps)>8 or self.remaining<len(steps):
            raise RuntimeError('Исчерпан лимит действий. Остановись.')
        self.remaining-=len(steps)
        # A launch deliberately transfers focus. The driver pins the new window
        # at wait_window, so only accept the isolated launcher sequence.
        launch=(len(steps)==2 and steps[0].get('action')=='hotkey'
                and [str(k).upper() for k in steps[0].get('keys',[])]==['SUPER','B']
                and steps[1].get('action')=='wait_window'
                and str(steps[1].get('app_class','')).lower()=='google-chrome')
        for s in steps:
            for x,y in [('x','y'),('end_x','end_y')]:
                if x in s and not desktop.contains(self.rect,s[x],s[y]):
                    raise RuntimeError('Точка за пределами видео.')
            if s.get('action') in ('hold','stroke','drag'):
                raise RuntimeError('Удержание и перетаскивание недоступны.')
            if s.get('action') in ('type','hotkey'):
                if desktop.focused(desktop.monitors())['name']!=self.output:
                    raise RuntimeError('Сначала сфокусируй окно в области видео.')
                if desktop.info('activewindow').get('address')!=self.window:
                    raise RuntimeError('Активное окно поменялось.')
                if 'F8' in [str(k).upper() for k in s.get('keys',[])]:
                    raise RuntimeError('Сочетание зарезервировано.')
                if launch:
                    args.pop('expected_window',None)
                elif self.window:
                    args['expected_window']=self.window

    def call(self,method,params):
        if method!='tools/call':
            return self.dispatch(method,params)
        try:
            self.check()
            name=params['name']
            self.validate(name,params.setdefault('arguments',{}))
            result=self.dispatch(method,params)
            if result.get('isError'):
                self.seen=False
                if any(word in str(result).lower() for word in ['manual control','unexpectedly','paused','intervention']):
                    self.ended=True
            else:
                if name=='video_frames': self.seen=True
                self.cursor=desktop.cursor_pos()
                active=desktop.info('activewindow')
                self.window=active.get('address')
                point=self.permit.with_suffix('.point')
                if name=='highlight':
                    args=params['arguments']
                    point.write_text(json.dumps(dict(x=args['x'],y=args['y'],label=args.get('label',''),
                        window=self.window,origin=self.rect[:2],output=self.output)))
                elif name=='computer':
                    point.unlink(missing_ok=True)
                    self.permit.with_suffix('.window').write_text(json.dumps(self.window))
                if name in ('computer','video_frames') and 'content' in result:
                    focus=desktop.focused(desktop.monitors())['name']==self.output
                    result['content'].append({'type':'text','text':json.dumps({
                        'focused_on_stream':focus,'active_class':active.get('class') if focus else None,
                        'browser_shortcut':'SUPER+B','close_focused_window':'SUPER+Q'})})
            return result
        except Exception as exc:
            self.ended=True
            return {'isError':True,'content':[{'type':'text','text':'Остановись. '+str(exc)}]}

def main():
    mcp=pilot.server
    mcp.tools={name:mcp.tools[name] for name in NAMES}
    session=Session(sys.argv[1],Path(sys.argv[2]),mcp.dispatch)
    # The installed driver calls this before each input and during mouse movement.
    original_check=video.ensure_enabled
    def guarded():
        session.check_permit()
        original_check()
    video.ensure_enabled=guarded
    mcp.dispatch=session.call
    mcp.run()

if __name__=='__main__':
    main()
