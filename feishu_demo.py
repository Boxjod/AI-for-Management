"""Render fictional Feishu replies from the existing project activity walkthrough."""
import json
from pathlib import Path

DEMO_PATH = Path(__file__).resolve().parent / 'examples' / 'feishu-progress-demo.json'
NEXT_STEPS = {
    't1': '等待沙箱订单接口开放，联调人工复核回写和审计导出。',
    't2': '配合沙箱联调，补测跨请求重复索赔及复核回写的幂等性。',
    't3': '补齐讽刺和混合情绪样本，安排第二位标注者复核 6 段争议样本。',
    't6': '配合第二位标注者复核声学描述，记录分歧并完成一致性统计。',
    't4': '扩大正式听评人数，重点复核数字读法和中英夹杂样本。',
    't5': '补齐供应商报价、正式听评结果和置信区间，完成对比报告。',
}
USAGE = '模拟进度｜模拟项目 p1｜模拟成员进度｜模拟成员 林沐｜模拟待办'
OVERVIEW = {'', '进度', '项目', '项目进度', '课题进度', '项目完成情况', '课题完成情况', '总览', '回复'}


def load_demo():
    data = json.loads(DEMO_PATH.read_text(encoding='utf-8'))
    if data.get('simulation') is not True:
        raise ValueError('Simulation fixture must be explicitly labelled')
    return data


def member_text(member, project, events):
    history = [e for e in events if e['student'] == member['id']]
    accepted = [e for e in history if e['outcome'] == 'accepted']
    stages = {m[0]: m[1] for m in project['milestones']}
    passed = [stages[key] for e in accepted for key in e['accepts']]
    latest = history[-1] if history else None
    lines = [f"{member['name']}｜{member['role']}",
             '已通过阶段验收：' + ('、'.join(passed) if passed else '暂无')]
    for event in accepted:
        lines.append(f"• {event['title']}：{event['output']}（{event['metrics']}）[{event['id']}]")
    if latest:
        lines.append(f"当前进展：{latest['review']} [{latest['id']}]")
    lines.append('下一步：' + NEXT_STEPS.get(member['id'], project['next']))
    return '\n'.join(lines)


def project_text(project, data, detailed=False):
    members = [s for s in data['students'] if s['project'] == project['id']]
    ids = {s['id'] for s in members}
    events = [e for e in data['events'] if e['student'] in ids]
    passed = {key for e in events if e['outcome'] == 'accepted' for key in e['accepts']}
    progress = sum(m[2] for m in project['milestones'] if m[0] in passed)
    lines = [f"{project['name']} [{project['id']}]", f'模拟里程碑进度：{progress}%',
             '已验收：' + '、'.join(m[1] for m in project['milestones'] if m[0] in passed),
             '待完成：' + ('、'.join(m[1] for m in project['milestones'] if m[0] not in passed) or '暂无')]
    if detailed:
        lines.extend(member_text(s, project, events) for s in members)
    else:
        for member in members:
            history = [e for e in events if e['student'] == member['id']]
            last = history[-1] if history else None
            lines.append(f"{member['name']}（{member['role']}）：{last['metrics'] if last else '尚无记录'}")
    lines.append('下一步：' + project['next'])
    return '\n\n'.join(lines)


def render_demo_reply(command):
    """Return None for regular queries; simulation never reads or mutates the database."""
    if not command.startswith('模拟'):
        return None
    data = load_demo()
    query = command[2:].strip()
    header = ('【模拟演示 · 非真实科研进度】\n'
              '按目录中的三个课题及“实施动态”演示记录编排。成员、指标、产物和时间均为虚构。\n'
              f"模拟时点：{data['snapshot']}；进度按已验收里程碑权重累计。")
    if query in OVERVIEW:
        content = '\n\n'.join(project_text(p, data) for p in data['projects'])
    elif query in {'成员', '成员进度', '学生进度'}:
        projects = {p['id']: p for p in data['projects']}
        content = '\n\n'.join(
            projects[s['project']]['short'] + '\n' + member_text(s, projects[s['project']], data['events'])
            for s in data['students'])
    elif query in {'待办', '风险', '待协调'}:
        content = '\n\n'.join(f"{p['short']} [{p['id']}]\n{p['next']}\n" + '\n'.join(
            f"• {s['name']}：{NEXT_STEPS.get(s['id'], p['next'])}"
            for s in data['students'] if s['project'] == p['id']) for p in data['projects'])
    else:
        member_query = query.startswith(('成员', '学生'))
        for prefix in ('项目', '课题', '成员', '学生'):
            if query.startswith(prefix):
                query = query[len(prefix):].lstrip(' :：')
                break
        if not query:
            return header + '\n\n请指定名称或 ID。\n' + USAGE
        candidates = data['students'] if member_query else data['projects']
        exact = [item for item in candidates if query.casefold() in {item['id'].casefold(), item['name'].casefold()}]
        matches = exact or [item for item in candidates if query.casefold() in item['name'].casefold()]
        if len(matches) != 1:
            content = ('未找到对应模拟记录。' if not matches else '匹配多个记录，请指定完整名称或 ID：\n' + '\n'.join(
                f"{item['name']} [{item['id']}]" for item in matches))
        elif member_query:
            student = matches[0]
            project = next(p for p in data['projects'] if p['id'] == student['project'])
            content = project['name'] + '\n\n' + member_text(student, project, data['events'])
        else:
            content = project_text(matches[0], data, detailed=True)
    return header + '\n\n' + content + '\n\n' + USAGE
