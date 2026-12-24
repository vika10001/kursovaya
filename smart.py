import json,re,http.client
from datetime import timedelta,date
from statistics import median
from nlp import parse
from difflib import SequenceMatcher

categories=['Личное','Работа','Учёба','Досуг','Здоровье','Разное']
def key(t):
    return ' '.join(re.findall(r'\w+',t.casefold().replace('ё','е')))
def personal(title,rows):
    matches=[]
    for r in rows:
        k=key(r['title'])
        score=SequenceMatcher(None,k,key(title)).ratio()
        if score>=.88 and len(k)>2 and not r.get('seriesCopy'):matches.append((score,r['id'],r))
    matches.sort(reverse=True)
    cats=[r['category'] for _,_,r in matches if r.get('corrected')]
    times=[r['minutes'] for _,_,r in matches if r.get('rated') and r.get('minutes')]
    return (cats[0] if cats else None,round(median(times)) if times else None)

def local(path,body=None):
    c=http.client.HTTPConnection('127.0.0.1',11434,timeout=120 if body else 1)
    try:
        c.request('POST' if body else 'GET','/api/'+path,json.dumps(body).encode() if body else None,{'Content-Type':'application/json'})
        r=c.getresponse()
        if r.status!=200:raise ValueError()
        return json.loads(r.read())
    finally:c.close()

def models():
    return [m['name'] for m in local('tags')['models'] if 'cloud' not in m['name'].lower()]
def interpret(text,today,rows,model=''):
    repeat=re.search(r'\b(ежедневно|каждый день|по будням|еженедельно|каждую неделю|кажд(?:ый|ую|ое)\s+(?:понедельник|вторник|среду|четверг|пятницу|субботу|воскресенье))\b',text,re.I)
    mode=''
    if repeat:
        term=repeat[0].lower()
        mode='daily' if term in ('ежедневно','каждый день') else 'work' if term=='по будням' else 'weekly'
        sub='' if term in ('ежедневно','каждый день','по будням','еженедельно','каждую неделю') else 'в '+term.split()[1]
        text=text[:repeat.start()]+sub+text[repeat.end():]
    a=parse(text,today)
    a['engine']='Локальная нейросеть MLP + правила'
    if mode:
        a['repeat']=mode
        if not a['day']:a['day']=str(today)
        if mode=='work':
            d=date.fromisoformat(a['day'])
            if d.weekday()>4:a['day']=str(d+timedelta(days=7-d.weekday()))
    if model:
        try:
            if model not in models():raise ValueError()
            schema={'type':'object','additionalProperties':False,'properties':{
                'title':{'type':'string'},'category':{'type':'string','enum':categories},
                **{k:{'type':['string','null']} for k in ('day','due','start','until')},
                'minutes':{'type':['integer','null']}},
                'required':['title','category','day','due','start','until','minutes']}
            prompt=f'''Сегодня {today}, день недели {today.isoweekday()} (1 — понедельник). Извлеки одну задачу из русского текста. Верни JSON. title — краткое русское название без даты и вводных слов, category из {categories}. day — дата действия, due — крайний срок. «К пятнице» означает только due, «в пятницу» только day. start — начало, until — время сдачи. Формат YYYY-MM-DD и HH:MM. minutes — только указанное число минут. Отсутствующие параметры null. Текст задачи: '''+text
            params=dict(model=model,prompt=prompt,format=schema,stream=False,options={'temperature':0,'num_ctx':4096,'num_predict':300})
            if model.startswith('qwen3:'):params['think']=False
            x=json.loads(local('generate',params)['response'])
            b=a.copy()
            proposed=x.get('title')
            if isinstance(proposed,str) and proposed.strip():
                clean=parse(proposed,today)['title']
                if clean:b['title']=clean[:180]
            if x.get('category') in categories:b['category']=x['category']
            # Never turn an explicit deadline into a scheduled task or vice versa.
            if not a['day'] and not a['due'] and re.search(r'\b(?:недел\w*|месяц\w*|выходн\w*|утром|вечером|сегодня|завтра|через|после|к|до)\b',text,re.I):
                k='due' if re.search(r'\b(?:срок|до|к|дедлайн)\b',text,re.I) else 'day'
                if x.get(k) and x[k]!=str(today):b[k]=date.fromisoformat(x[k]).isoformat()
            if not a['start'] and not a['until'] and re.search(r'\b(?:полдень|полночь|часа|часов|половин\w*)\b',text,re.I):
                k='start' if b['day'] else 'until'
                if (b['day'] or b['due']) and re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',str(x.get(k))):b[k]=x[k]
            if not b['minutes'] and type(x.get('minutes'))==int and 0<x['minutes']<=1440:b['hint']=x['minutes']
            a=b
            a['engine']='Ollama · '+model
        except Exception:a['engine']='Модель недоступна. Использован встроенный разбор.'
    cat,n=personal(a['title'],rows)
    if cat:a.update(category=cat,personalCategory=True)
    if n and not a['minutes']:a.update(hint=n,personalTime=True)
    return a

def series(a):
    mode=a.pop('repeat','')
    count=int(a.pop('count',1)) if mode else 1
    if mode and (mode not in ('daily','weekly','work') or not 2<=count<=52 or not a['day'] or a.get('id')):raise ValueError('Укажите первый день и число повторений от 2 до 52 для новой задачи')
    if mode and mode=='work' and date.fromisoformat(a['day']).weekday()>4:raise ValueError('Выберите рабочий день')
    for i in range(count):
        if i:
            delta=7 if mode=='weekly' else 3 if mode=='work' and date.fromisoformat(a['day']).weekday()==4 else 1
            for k in ('day','due'):
                if a[k]:a[k]=str(date.fromisoformat(a[k])+timedelta(days=delta))
            a['seriesCopy']=True
        yield dict(a)

