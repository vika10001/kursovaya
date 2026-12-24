import smart,assistant_logic
from nlp import parse
from flask import Flask,request,jsonify,g,send_from_directory
LOCAL_OWNER = 1
from datetime import datetime,date,timedelta
from pathlib import Path
import sqlite3,json,uuid

root=Path(__file__).parent.resolve()
app=Flask(__name__)
app.config.update(MAX_CONTENT_LENGTH=8388608,DB=root/'plan3.db')
app.json.ensure_ascii=False
def now():return datetime.now()
def db():
    if 'db' not in g:
        g.db=sqlite3.connect(app.config['DB'])
        g.db.row_factory=sqlite3.Row
        g.db.executescript('''CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,name TEXT UNIQUE,password TEXT,imported INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS items(id INTEGER PRIMARY KEY AUTOINCREMENT,owner INTEGER,data TEXT);''')
    return g.db
@app.teardown_appcontext
def close(e):
    if 'db' in g:g.db.close()
@app.before_request
def guard():
    if request.method=='POST' and not request.is_json:return 'JSON',415
@app.errorhandler(ValueError)
@app.errorhandler(OverflowError)
def bad(e):return jsonify(error=str(e) if str(e) and str(e)[0].isupper() else 'Проверьте дату, время и длительность'),400
@app.get('/')
def home():return send_from_directory(root,'index.html')
def all_items():
    return [dict(json.loads(r['data']),id=r['id']) for r in db().execute('SELECT * FROM items WHERE owner=?',(LOCAL_OWNER,))]
def items():return [a for a in all_items() if not a.get('deleted')]
def write(a):
    i=a.pop('id',None)
    if a.get('done'):
        if not a.get('completed'):a['completed']=now().isoformat(timespec='seconds')
    else:a.pop('completed',None)
    args=LOCAL_OWNER,json.dumps(a,ensure_ascii=False)
    if i is None:db().execute('INSERT INTO items(owner,data) VALUES(?,?)',args)
    elif not db().execute('UPDATE items SET data=? WHERE owner=? AND id=?',(args[1],args[0],i)).rowcount:raise ValueError('Нет такой задачи')
def minute(t):return int(t[:2])*60+int(t[3:])
def timefmt(n):return f'{n//60:02}:{n%60:02}'
def check(a):
    if not a['title'].strip():raise ValueError('Введите название')
    for k in ('day','due'):
        if a[k]:a[k]=date.fromisoformat(a[k]).isoformat()
    for k in ('start','until'):
        if a[k]:a[k]=datetime.strptime(a[k],'%H:%M').strftime('%H:%M')
    if a['start'] and not a['day'] or a['until'] and not a['due']:raise ValueError('Укажите дату для времени')
    if a['minutes'] is not None and not 1<=a['minutes']<=1440:raise ValueError('Длительность от 1 до 1440 минут')
    end=minute(a['start'])+(a['minutes'] or 0) if a['start'] else 0
    if end>1440:raise ValueError('Интервал выходит за границы дня')
    if a['due'] and (a['day']>a['due'] or a['day']==a['due'] and a['until'] and end>minute(a['until'])):raise ValueError('Выполнение позже срока')
def intervals(rows,d,skip=None):
    return sorted((minute(a['start']),minute(a['start'])+(a['minutes'] or 0)) for a in rows if a.get('id')!=skip and a['day']==d and a['start'] and not a.get('done'))
def fit(busy,t,n):
    for l,r in busy:
        if t==l or t<r and (t>=l or t+n>l):t=max(r,l+1)
    return t
def schedule(rows,d,left,right):
    today=str(now().date())
    if d<today or left>=right:raise ValueError('Выберите текущий или будущий день и корректные границы')
    if d==today:left=max(left,now().hour*60+now().minute+1)
    busy=intervals(rows,d)
    moves=[];notes=[]
    for a in sorted(rows,key=lambda a:(a['due'] or '9999',a['until'] or '24:00',not a['high'],bool(a.get('low')),a['id'])):
        if a.get('done') or a['start'] or a['day'] not in ('',d):continue
        n=a['minutes']
        if not n:notes.append(a['title']+' — нет оценки времени');continue
        lo,hi={'утром':(0,720),'днём':(720,1080),'днем':(720,1080),'вечером':(1080,1440)}.get(a.get('period'),(0,1440))
        t=fit(busy,max(left,lo),n)
        limit=min(right,minute(a['until'])) if a['due']==d and a['until'] else right
        if a['due'] and a['due']<d or t+n>min(hi,limit):notes.append(a['title']+' — нет окна до срока или конца дня');continue
        busy.append((t,t+n));busy.sort()
        moves.append(dict(a,day=d,start=timefmt(t)))
    return dict(moves=moves,notes=notes)
@app.get('/api/state')
def state():return jsonify(trash=[a for a in all_items() if a.get("deleted")],rows=items(),today=str(now().date()),first=not db().execute('SELECT 1 FROM users WHERE id=1 AND imported=1').fetchone())
@app.post('/api/<op>')
def action(op):
    a=request.json
    if op=='assist':return jsonify(assistant_logic.assist(a['text'],now().date(),items(),a.get('model','')))
    if op=='steps':return jsonify(assistant_logic.suggest(a['title'],a.get('model','')))
    if op=='models':
        try:return jsonify(models=smart.models())
        except Exception:return jsonify(models=[])
    if op=='parse':return jsonify(smart.interpret(a['text'],now().date(),items(),a.get('model')))
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        rows=items()
        if op=='restore':
            item=next((x for x in all_items() if x['id']==a['id'] and x.get('deleted')),None)
            if not item:raise ValueError('Задачи уже нет в корзине')
            item.pop('deleted')
            if item.get('start') and not item.get('done'):
                t=minute(item['start'])
                if fit(intervals(rows,item['day']),t,item['minutes'] or 0)!=t:raise ValueError('Время занято. Сначала перенесите другую задачу')
            write(item)
        elif op=='recover':
            if a.get('format')!='Sage-1' or not isinstance(a.get('rows'),list):raise ValueError('Выберите резервную копию Ежедневно')
            seen={json.dumps({k:v for k,v in x.items() if k!='id'},sort_keys=True) for x in all_items()}
            count=0
            for x in a['rows']:
                if not isinstance(x,dict) or not all(isinstance(x.get(k),str) for k in ('title','day','due','until','start','category')) or not {'minutes','high'}<=x.keys():raise ValueError('Некорректная запись')
                if x['minutes'] is not None and type(x['minutes'])!=int:raise ValueError('Некорректная длительность')
                if any(not isinstance(x.get(k,[]),list) for k in ('steps','sessions')):raise ValueError('Проверьте данные')
                if any(not isinstance(t,dict) or type(t.get('seconds'))!=int for t in x.get('sessions',[])):raise ValueError('Некорректное время')
                if any(not isinstance(t,dict) or not isinstance(t.get('text'),str) for t in x.get('steps',[])):raise ValueError('Некорректные шаги')
                if x.get('completed'):datetime.fromisoformat(str(x['completed']))
                x.pop('id',None)
                check(x)
                key=json.dumps(x,sort_keys=True)
                if key not in seen:
                    seen.add(key);write(x);count+=1
            return jsonify(count=count)
        elif op=='focus':
            item=next((x for x in rows if x['id']==a['id']),None)
            if not item:raise ValueError('Задача удалена')
            sessions=item.setdefault('sessions',[])
            if not any(t['key']==a['key'] for t in sessions):
                sessions.append(dict(key=a['key'],seconds=max(0,min(1500,int(a['seconds']))),date=str(now().date())))
                write(item)
        elif op=='batch':
            if not 1<=len(a['tasks'])<=100:raise ValueError('Проверьте число задач')
            for task in a['tasks']:
                if task.get('repeat'):raise ValueError('Повторы задайте отдельно')
                check(task)
                if task['start'] and not task.get('done'):
                    start=minute(task['start'])
                    if fit(intervals(rows,task['day'],task.get('id')),start,task['minutes'] or 0)!=start:
                        raise ValueError('Пересечение в расписании. Измените время: '+task['title'])
                write(task.copy())
                rows=items()
        elif op=='split':
            if a.get('done') or a.get('start'):raise ValueError('Для этапов нужна открытая задача без времени начала')
            n=int(a.pop('parts'))
            a['minutes']=int(a.get('minutes') or 0)
            if not 2<=n<=14 or not a['minutes']:raise ValueError('Выберите 2–14 дней и длительность этапа')
            first=date.fromisoformat(a['day']) if a['day'] else now().date()
            if first<now().date():raise ValueError('Укажите первый день начиная с сегодняшнего')
            title=a['title']
            for i in range(n):
                part=dict(a,title=f'{title} · {i+1}/{n}',day=str(first+timedelta(days=i)))
                if i:part.pop('id',None)
                if part['due'] and part['day']>part['due']:raise ValueError('До срока не хватает дней. Уменьшите число этапов или измените дату начала')
                check(part)
                write(part)
        elif op=='save':
            a['minutes']=int(a['minutes']) if a.get('minutes') not in ('',None) else None
            group=a.pop('editSeries',False)
            if a.get('repeat'):a['series']=uuid.uuid4().hex
            tasks=list(smart.series(a))
            if group:
                old=next((r for r in rows if r['id']==a.get('id')),None)
                if not old or not old.get('series'):raise ValueError('Серия не найдена')
                tasks=[]
                for r in rows:
                    if r.get('series')!=old['series'] or r.get('done'):continue
                    new=dict(r)
                    for key in ('title','category','high','low','minutes','start','until','description','comments','reminder','period','steps'):
                        if a.get(key)!=old.get(key):new[key]=a.get(key)
                    for k in ('day','due'):
                        if a[k]!=old[k]:
                            if not a[k]:new[k]=''
                            elif r.get('day') and old.get('day'):new[k]=str(date.fromisoformat(a[k])+(date.fromisoformat(r['day'])-date.fromisoformat(old['day'])))
                            else:new[k]=a[k]
                    tasks.append(new)
                rows=[r for r in rows if r.get('series')!=old['series'] or r.get('done')]
            for task in tasks:
                check(task)
                if task['start'] and not task.get('done'):
                    t=minute(task['start'])
                    alt=fit(intervals(rows,task['day'],task.get('id')),t,task['minutes'] or 0)
                    if alt!=t:raise ValueError('Конфликт '+task['day']+'. '+('Попробуйте '+timefmt(alt) if alt+(task['minutes'] or 0)<1440 else 'Выберите другой день'))
                rows.append(dict(task,id=task.get('id',-len(rows)-1)))
                write(task)
        elif op=='delete':
            task=next((x for x in rows if x['id']==a['id']),None)
            if not task:raise ValueError('Задача отсутствует')
            task['deleted']=now().isoformat(timespec='seconds')
            write(task)
        elif op=='plan':
            result=schedule(rows,date.fromisoformat(a['day']).isoformat(),minute(a['left']),minute(a['right']))
            if 'apply' in a:
                if a['apply']!=result['moves']:raise ValueError('План изменился. Обновите предложения')
                for move in result['moves']:write(move)
            else:return jsonify(result)
        elif op=='import':
            c.execute("INSERT OR IGNORE INTO users(id,name,password) VALUES(1,NULL,NULL)")
            if not c.execute('UPDATE users SET imported=1 WHERE id=1 AND imported=0').rowcount:raise ValueError('Импорт недоступен')
            path=root/'tasks.db'
            if not path.exists():path=root.parent/'Plan-v2'/'tasks.db'
            if not path.exists():raise ValueError('Скопируйте tasks.db из Plan-v2 в папку приложения')
            old=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)
            try:
                for r in old.execute('SELECT title,day,start,minutes,category,high,done FROM tasks'):
                    x=parse(r[0],date.fromisoformat(r[1]))
                    if not x['day'] and not x['due']:x['day']=r[1]
                    x.update(start=r[2],minutes=r[3],category=r[4],high=bool(r[5]),done=bool(r[6]),source=r[0])
                    if x['start'] and not x['day']:x['day']=x['due']
                    write(x)
            finally:old.close()
        else:raise ValueError('Неизвестная операция')
    return jsonify(ok=True)
if __name__=='__main__':
    import webbrowser,threading
    threading.Timer(1,webbrowser.open,args=['http://127.0.0.1:5057']).start()
    app.run(port=5057)
