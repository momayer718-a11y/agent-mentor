"""Feishu enterprise self-built app. Every scope has a feature owner."""
from urllib.parse import urlencode
import re

TENANT = {
    '核验已发布应用权限和事件': 'application:application:self_manage',
    '群内提问、私聊接收和上下文回读': 'im:message.group_at_msg:readonly im:message.p2p_msg:readonly im:message:readonly',
    '机器人原消息回复、纠错、撤回、附件': 'im:message:send_as_bot im:message:update im:message:recall im:resource',
    '群、成员与反馈': 'im:chat:read im:chat.members:read contact:user.base:readonly im:message.reactions:read im:message.reactions:write_only',
    '教学副本及素材发布': 'docx:document:create docx:document:write_only docs:document:copy docs:document.media:upload drive:file:upload space:folder:create',
    '教学示例表': 'sheets:spreadsheet:create sheets:spreadsheet.meta:write_only sheets:spreadsheet:write_only',
}
USER = {
    '教师身份与检索': 'contact:user.basic_profile:readonly search:docs:read docs:secure_label:readonly',
}
BOTH = {
    '知识库节点与目录': 'wiki:space:read wiki:node:read wiki:node:retrieve space:document:retrieve drive:drive.metadata:readonly',
    '读取文档、白板、评论和附件': 'docx:document:readonly docs:document.content:read docs:document.media:download docs:document.comment:read drive:file:download board:whiteboard:node:read',
    '核验访问、复制和可见范围': 'docs:permission.member:auth docs:permission.member:retrieve docs:permission.setting:read',
    '电子表格与多维表格': 'sheets:spreadsheet.meta:read sheets:spreadsheet:read base:app:read base:table:read base:field:read base:view:read base:record:read',
}
EVENT='im.message.receive_v1'
def scopes(groups):
    return sorted(set(' '.join([*groups.values(),*BOTH.values()]).split()))

PLAN={'tenant':scopes(TENANT),'user':scopes(USER)}

def validate(app):
    if not re.fullmatch('cli_[A-Za-z0-9]{6,64}',app):
        raise ValueError('请输入飞书自建应用 App ID，例如 cli_ 开头的标识，不要输入密钥')
    return app

def apply_url(app, requested=None):
    requested = PLAN if requested is None else requested
    codes=sorted(set().union(*requested.values()))
    if not codes or not set(codes)<=set(PLAN['tenant']+PLAN['user']):
        raise ValueError('权限清单为空或包含未知项')
    return 'https://open.feishu.cn/page/scope-apply?'+urlencode({'clientID':validate(app),'scopes':','.join(codes)})

def inspect_version(payload):
    rows=payload.get('data',payload).get('items',[])
    live=next((v for v in rows if v.get('status')==1 and v.get('publish_time') not in (None,'','0',0)),None)
    if not live:
        raise ValueError('尚无可核验的已发布版本，请完成发布或联系管理员')
    enabled={k:set() for k in PLAN}
    for grant in live.get('scopes',[]):
        for token in grant.get('token_types') or []:
            if token in enabled:
                enabled[token].add(grant['scope'])
    return enabled, EVENT in {e['event_type'] for e in live.get('event_infos',[])}

def missing(enabled):
    return {k:sorted(set(v)-enabled[k]) for k,v in PLAN.items()}
