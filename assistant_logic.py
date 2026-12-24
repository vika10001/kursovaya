import re,json
from datetime import timedelta
import smart
from nlp import parse

def suggest(title,model):
    if model:
        try:
            if model not in smart.models():raise ValueError
            schema={'type':'object','properties':{'steps':{'type':'array','items':{'type':'string'},'minItems':3,'maxItems':7}},'required':['steps']}
            params=dict(model=model,format=schema,stream=False,options={'temperature':0.15,'num_predict':400},
                prompt='Предложи 3–7 коротких конкретных шагов на русском языке для выполнения задачи. Каждый шаг начинается с глагола. Не нумеруй. JSON steps. Задача: '+title[:400])
            if model.startswith('qwen3:'):params['think']=False
            steps=json.loads(smart.local('generate',params)['response'])['steps']
            clean=list(dict.fromkeys(x.strip()[:160] for x in steps if isinstance(x,str) and x.strip()))
            if len(clean)>=3:return dict(steps=clean[:7],engine=model)
        except Exception:pass
    if re.search('курсов|диплом|реферат|доклад',title,re.I):
        steps=['Уточнить требования и составить план','Подобрать источники','Написать обзор','Подготовить практический пример','Проверить выводы и оформление','Подготовить выступление']
    elif re.search('поездк|путешеств',title,re.I):
        steps=['Выбрать даты и маршрут','Составить бюджет','Забронировать билеты и жильё','Проверить документы','Собрать вещи']
    else:steps=['Уточнить ожидаемый результат','Подготовить материалы','Выполнить основную работу','Проверить результат']
    return dict(steps=steps,engine='Шаблон без языковой модели')

def match(text,rows):
    words=re.findall(r'[а-яёa-z0-9]{3,}',text.lower())
    scored=[]
    for a in rows:
        if a.get('done'):continue
        title=a['title'].lower()
        score=sum(1 for w in words if w[:min(5,len(w))] in title)
        if score:scored.append((score,a['id']))
    return [i for s,i in scored if s==max(x[0] for x in scored)]

def assist(text,today,rows,model=''):
    raw=text.strip()
    s=raw.lower().strip(' .?!')
    if not s:raise ValueError('Введите запрос')
    if re.match(r'^(что\b|какие\b|покажи|напомни что|есть ли|когда\b|список задач)',s):
        monday=today-timedelta(days=today.weekday())
        if 'выходн' in s:
            left=monday+timedelta(days=5);right=left+timedelta(days=1)
        elif 'недел' in s:
            left=monday+timedelta(days=7 if 'следующ' in s else 0)
            right=left+timedelta(days=6)
            if 'до конца' in s:left=today
        else:
            d=parse(s,today)
            left=right=d['day'] or d['due'] or ''
        ids=[a['id'] for a in rows if not a.get('done') and (not left or any(str(left)<=a[k]<=str(right) for k in ('day','due')))]
        if 'важн' in s:ids=[a['id'] for a in rows if a['id'] in ids and a['high']]
        if s.startswith('когда'):
            found=match(s,rows)
            ids=[i for i in ids if i in found]
        return dict(kind='show',ids=ids,period=(str(left)+' — '+str(right)) if left else 'Открытые дела')
    cmd=re.match(r'^(?:пожалуйста,? )?(перенеси|перенести|перемести|отмени|отменить|удали|заверши|отметь)\s+(.+)',s)
    if cmd:
        verb,q=cmd.groups()
        mode='move' if verb.startswith('пер') else 'done' if verb.startswith(('зав','отме'+'ть')) else 'delete'
        result=dict(kind=mode)
        if mode=='move':
            pieces=re.split(r'\s+на\s+',q)
            target=pieces[-1] if len(pieces)>1 else q
            if re.fullmatch(r'\d{1,2}(?::\d\d)?',target):target='в '+target
            when=parse(target,today)
            result.update(day=when['day'] or when['due'],start=when['start'],deadline='срок' in q or 'дедлайн' in q)
            if when['start'] and re.fullmatch(r'в \d{1,2}(?::\d\d)?',target):result['day']=''
            if not (result['day'] or result['start']):raise ValueError('Уточните новую дату или время, например «на пятницу»')
            q=' на '.join(pieces[:-1]) or when['title']
        result['ids']=match(q,rows)
        return result
    parts=re.split(r'\s*(?:;|\n|,\s*(?:(?:а|и|потом|затем|после этого)\s+)?(?=(?:потом |затем |вечером |утром |днём |в \d|[а-яё]+ть(?:ся)?\b))|\s+(?:а потом|затем|потом|и ещё|и еще)\s+|\s+и\s+(?=[а-яё]+ть(?:ся)?\b))\s*',raw,flags=re.I)
    parts=[re.sub('^(?:потом|затем|а потом) +','',v.strip(),flags=re.I) for v in parts if v.strip()]
    if len(parts)>10:raise ValueError('За один раз можно добавить до 10 дел')
    drafts=[];day=''
    for p in parts:
        part=re.search(r'\b(утром|днём|днем|вечером)\b',p,re.I)
        if part:p=p[:part.start()]+p[part.end():]
        # Single tasks keep the full model. Lists use the fast local classifier.
        a=smart.interpret(p,today,rows,model if len(parts)==1 else '')
        if re.search(r'если (?:будет|останется) время|по возможности|не срочно|низкий приоритет',p,re.I):
            a.update(low=True,high=False)
        elif re.search(r'обязательно|горят сроки|сроки горят|нельзя забыть|крайне важно|очень надо',p,re.I):
            a.update(high=True,low=False)
        a['title']=re.sub(r'^(?:если (?:будет|останется) время|по возможности|горят сроки|нельзя забыть|низкий приоритет)[, :–-]*','',a['title'],flags=re.I)
        a['title']=a['title'][:1].upper()+a['title'][1:]
        if not a.get('personalCategory') and re.search(r'курсов(ая|ой|ую)|защит[аыу] диплом|отч[её]т по практике|доклад по (экономике|информатике)|лабораторн',p,re.I):
            a['category']='Учёба'
        if day and not a['due'] and (not a['day'] or a['start'] and not re.search(r'завтра|сегодня|недел|понедель|вторник|среду|четверг|пятниц|суббот|воскрес|числа|\d[./]\d',p,re.I)):a['day']=day
        if part:
            a['period']=part[1].lower()
            a['day']=a['day'] or day or str(today)
        day=a['day'] or day
        a['source']=raw
        drafts.append(a)
    return dict(kind='add',drafts=drafts)

