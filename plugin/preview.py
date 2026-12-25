"""Replay a normalized IM event without credentials or sending messages."""
import re,time

def preview(course,event):
    if (event.get('type')!='im.message.receive_v1' or event.get('chat_type')!='group'
        or event.get('sender_type')!='user' or event.get('message_type')!='text'
        or not course.get('chat_id') or event.get('chat_id')!=course['chat_id']
        or not course.get('bot_id') or not event.get('sender_id') or not event.get('message_id')
        or not any(x.get('id')==course['bot_id'] for x in event.get('mentions',[]))):
        return {'status':'ignored'}
    text=event.get('content','')
    for m in event['mentions']:
        if m.get('key'): text=text.replace(m['key'],'')
    lessons=[l for l in course['lessons'] if l.get('approved') is True
             and l.get('expires',0)>time.time() and l.get('chat_id')==course['chat_id']
             and any(w and w in text for w in l['keywords'])]
    if len(lessons)!=1:return {'status':'teacher_review'}
    lesson=lessons[0]
    return {'status':'preview_only','reply_to':event['message_id'],'answer':lesson['answer'],
            'reference':lesson['reference']}
