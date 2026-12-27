"""Point at an element in a live Screen Pilot frame, without injecting a click."""
import json
import re
import backend

VISUAL=re.compile(r'\b(где|куда|покажи\w*|показать|выдели\w*|подсвети\w*|найди\w*|расположен\w*|'
                  r'находится|как (?:найти|открыть|попасть|перейти)|что это|что за|на экране|'
                  r'show|where|point|find|highlight|which button)\b',re.I)

SCHEMA={'type':'object','properties':{
    'answer':{'type':'string'}, 'visible':{'type':'boolean'},
    'x':{'type':'integer'},'y':{'type':'integer'},'label':{'type':'string'}},
    'required':['answer','visible','x','y','label'],'additionalProperties':False}

RULES=('Приложен свежий кадр из видеопотока Screen Pilot. Если цель видна, ответь сразу по нему. '
       'Само приложение нарисует кольцо по твоим координатам. Не вызывай highlight повторно. '
       'Укажи центр видимой цели в долях ОТ ВСЕГО КАДРА от 0 до 1000, верхний левый угол (0,0), '
       'нижний правый (1000,1000). Никаких смещений монитора в ответе! Поле visible=true, '
       'label — короткая русская подпись, answer — пояснение на русском. '
       'Если нужна навигация, сначала video_frames, затем computer, затем оцени новый полный кадр. '
       'Если цель скрыта, укажи следующий видимый шаг. Если нет подходящего объекта, '
       'visible=false, x=0, y=0, label пустой. Не выдумывай координаты.')


def global_point(rect,x,y):
    if not all(type(n) is int and 0<=n<=1000 for n in (x,y)):
        return None
    a,b,w,h=rect
    return a+round(x*(w-1)/1000), b+round(y*(h-1)/1000)


def context(output):
    meta,jpeg=backend.frame()
    import desktop
    if meta['output']!=output:
        raise RuntimeError('Сменился источник видео Screen Pilot.')
    return (meta,desktop.info('activewindow').get('address')),jpeg


def finish(message,snapshot,permit):
    try:
        result=json.loads(message)
        text=result['answer'].strip()
    except (ValueError,KeyError,TypeError,AttributeError):
        raise RuntimeError('Не удалось разобрать подсказку. Повтори вопрос.') from None
    if not text:
        raise RuntimeError('Пустой ответ. Повтори вопрос.')
    meta,window=snapshot
    point=global_point(meta['rect'],result.get('x'),result.get('y'))
    if result.get('visible') is True and point:
        # An intentional change of window is recorded by the guarded driver.
        try:
            new_window=permit.with_suffix('.window')
            if new_window.exists():
                window=json.loads(new_window.read_text())
            import desktop, overlay
            from video import request
            current=request()[0]
            if (current.get('output')==meta['output'] and current.get('rect')==meta['rect']
                    and not current.get('error') and current.get('age_ms',1000)<=500
                    and desktop.info('activewindow').get('address')==window
                    and not backend.PAUSE.exists()):
                overlay.show(*point,str(result.get('label',''))[:42],9000,
                             origin=meta['rect'][:2],output=meta['output'])
        except (OSError,RuntimeError,ImportError,ValueError,TypeError):
            pass
    return text
