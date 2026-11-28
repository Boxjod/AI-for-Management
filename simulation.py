"""Thirty-minute server-side classroom simulation, isolated from the real workspace."""
import json
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from flask import jsonify, request


DURATION = 30 * 60
SCENARIOS = json.loads((Path(__file__).resolve().parent / 'examples' / 'simulation_scenarios.json').read_text(encoding='utf-8'))
STUDENTS = SCENARIOS['students']
# Each accepted result contains the actual rubric terms; generated code alone earns no credit.
DELIVERIES = {
    't1': [(3, '退赔规则与案例集100条已核对归档，包含破损、漏发、超期与证据不足。'),
           (12, '判定流程已执行100条回放，规则依据和退款金额明细逐条保存，96条与人工标签一致。'),
           (25, '人工复核回写通过沙箱联调，审计日志保存证据引用和规则版本，重复请求返回一致结果。')],
    't2': [(4, '风险案例已整理100条，覆盖重复索赔、证据缺失和金额越界。'),
           (19, '异常分支回归24条全部通过，证据不足与金额越界均转人工，并保留工单编号。')],
    't3': [(4, '情绪标签已完成复核，按说话人隔离划分80/20/20段音频，跨集合说话人重叠为0。'),
           (15, '固定20段测试集的 Macro-F1 为0.71，混淆矩阵与逐样本预测已保存，配置和随机种子已归档。')],
    't4': [(3, '粤语测试集100句已校对，覆盖声调、多音字、数字读法及中英夹杂。'),
           (18, '盲听试评由5人完成，匿名随机播放并保存逐人逐句评分，评分范围为1至5。'),
           (26, '评分规范已归档，包含发音准确度、自然度、韵律锚点和随机播放种子。')],
    't5': [(5, '模型版本A-v1和B-v1及音色参数已归档，文本固定，输出24kHz单声道。'),
           (17, '两种系统的音频样本共200条已校验，文本与音频编号一一对应，全部可以解码。')],
    't6': [(7, '音高、能量和语速特征已提取，clip-018基频由168升至224Hz，相对能量增加3.1dB。'),
           (21, '时间戳与声学证据逐段试听对齐，20段中2处边界已修订并复核，保留修改记录。')],
}
FAILURES = {('t3', 2): '语音接口超时，切分音频后重试。',
            ('t5', 9): 'TTS 服务限流，降低并发后从断点重试。',
            ('t2', 16): '重复索赔测试发现订单级去重漏洞，需要修复。'}
WORK_ITEMS = ['检查输入样本', '完善处理函数', '调试边界条件', '执行小批次测试', '核对输出差异', '整理运行记录']
PROJECT_DIRS = {'p1': 'after-sales-agent', 'p2': 'speech-emotion', 'p3': 'cantonese-tts'}


class ClassroomSimulation:
    def __init__(self, app, db, lock, evaluate, clock=time.monotonic, background=True):
        self.app, self.db, self.lock, self.evaluate, self.clock = app, db, lock, evaluate, clock
        self.started = clock()
        self.started_at = datetime.now(timezone.utc)
        self.run_id = uuid.uuid4().hex[:12]
        self.finished = set()
        self.error = None
        self.stop_event = threading.Event()
        self.thread = None
        self.plan = []
        self._setup()
        for index, student in enumerate(STUDENTS):
            source = [e for e in SCENARIOS['events'] if e['student'] == student['id']]
            for cycle in range(30):
                scenario = source[min(len(source)-1, cycle * len(source) // 30)]
                failure = FAILURES.get((student['id'], cycle))
                recovery = FAILURES.get((student['id'], cycle-1))
                if failure or recovery:
                    failed_index = next(i for i, item in enumerate(source) if item['outcome']=='failed')
                    scenario = source[min(len(source)-1, failed_index + bool(recovery))]
                start = cycle * 60 + index * 5
                channel = scenario['channel']
                # Interleave coding and local tests with provider calls instead of billing every action.
                if cycle % 3 == 1 and not failure and not recovery:
                    channel = 'local'
                delivery = next((text for step, text in DELIVERIES[student['id']] if step == cycle), None)
                title = ('验收：' + scenario['title']) if delivery else ('修复并重试' if recovery else WORK_ITEMS[cycle % 6]) + ' · ' + scenario['title']
                model = scenario['model'] if channel != 'local' else ('pytest' if student['project']=='p1' else 'librosa / Praat' if student['project']=='p2' else 'pandas / 音频校验')
                prompt = (650 + (cycle * 137 + index * 251) % 2000) if channel == 'model' and not failure else 0
                completion = (180 + (cycle * 79 + index * 113) % 700) if prompt else 0
                self.plan.append(dict(id=f'sim-{self.run_id}-{student["id"]}-{cycle:02}',
                    student=student, cycle=cycle, start=start, end=start+26+index%3,
                    title=title, tool=student['tool'], model=model, channel=channel, delivery=delivery,
                    failure=failure, recovery=recovery, prompt=prompt, completion=completion,
                    chars=(120+cycle*8) if channel=='tts' and not failure else 0,
                    scenario=scenario, directory=f'D:/students/{student["id"]}/{PROJECT_DIRS[student["project"]]}'))
        self.plan.sort(key=lambda e: (e['end'], e['id']))
        if background:
            self.thread = threading.Thread(target=self._worker, daemon=True, name='classroom-simulation')
            self.thread.start()

    def _setup(self):
        with self.db() as conn:
            columns = {r['name'] for r in conn.execute('PRAGMA table_info(usage)')}
            for name, kind in [('simulation_status','TEXT'), ('simulation_tool','TEXT'),
                               ('simulation_duration_ms','INTEGER'), ('tts_characters','INTEGER')]:
                if name not in columns:
                    conn.execute(f'ALTER TABLE usage ADD COLUMN {name} {kind}')
            for s in STUDENTS:
                directory = f'D:/students/{s["id"]}/{PROJECT_DIRS[s["project"]]}'
                conn.execute('INSERT OR IGNORE INTO directory_rules VALUES (?,?,?,?,?,?,?)',
                    ('sim-directory-'+s['id'], s['id'], s['project'], 'project', directory.casefold(),
                     'demo-laptop-'+s['id'], self.timestamp(0)))

    def timestamp(self, seconds):
        return (self.started_at + timedelta(seconds=seconds)).isoformat(timespec='seconds')

    def elapsed(self):
        return max(0, min(DURATION, self.clock() - self.started))

    def tick(self):
        with self.lock:
            elapsed = self.elapsed()
            for event in self.plan:
                if event['end'] > elapsed or event['id'] in self.finished:
                    continue
                self._complete(event)
                self.finished.add(event['id'])

    def _complete(self, e):
        s, rid = e['student'], e['id']
        summary = e['delivery'] or (e['failure'] if e['failure'] else
            f'第{e["cycle"]+1}轮开发记录：{e["title"]}，保存本轮输入、运行配置与差异记录。')
        input_text = f'【模拟学生开发】{summary}\n工作目录：{e["directory"]}；批次：{e["cycle"]+1}。'
        output = e['failure'] or (('修复后重试成功，已保存本轮结果。' if e['recovery'] else '') +
            (e['delivery'] if e['delivery'] else f'第{e["cycle"]+1}轮处理完成。{e["scenario"]["output"]}'))
        result = 'failed' if e['failure'] else 'accepted' if e['delivery'] else 'completed'
        content = f'【调用输入】\n{input_text}\n【模型输出】\n{output}'
        with self.db() as conn:
            conn.execute('''INSERT OR IGNORE INTO usage
                (id,student,model,tokens,created_at,source,project_id,task_id,prompt_tokens,completion_tokens,
                 input_text,output_text,request_id,category,working_directory,session_id,device_id,
                 attribution_reason,accounting_status,simulation_status,simulation_tool,simulation_duration_ms,tts_characters)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                (rid,s['name'],e['model'],e['prompt']+e['completion'],self.timestamp(e['end']),
                 '连续模拟 · 学生开发',s['project'],s['id'],e['prompt'],e['completion'],input_text,output,rid,
                 'project',e['directory'],f'sim-{self.run_id}-{s["id"]}-session-{e["cycle"]//5+1}',
                 'demo-laptop-'+s['id'],'模拟设备工作目录 → 项目','reported',result,e['tool'],
                 (e['end']-e['start'])*1000,e['chars']))
            conn.execute('''INSERT OR IGNORE INTO evidence (id,task_id,title,content,source,reported_progress,blocker,created_at,fingerprint,request_id) VALUES (?,?,?,?,?,?,?,?,?,?)''',
                ('ev-'+rid,s['id'],'模拟 · '+e['title'],content,'Token 日志自动读取 · 连续模拟',None,
                 e['failure'] or '',self.timestamp(e['end']),rid,rid))
            conn.execute("UPDATE evidence SET origin='simulation' WHERE id=?", ('ev-'+rid,))
            if e['delivery'] and not e['failure']:
                from engine import offline_assess
                from verification import save_review
                task = dict(conn.execute('SELECT * FROM tasks WHERE id=?', (s['id'],)).fetchone())
                task['criteria'] = json.loads(task['criteria'])
                item = dict(conn.execute('SELECT * FROM evidence WHERE id=?', ('ev-'+rid,)).fetchone())
                for decision in offline_assess(task, [item]):
                    if decision['status'] == 'pass':
                        save_review(conn, rid+'-'+decision['criterion_id'], item, decision['criterion_id'],
                                    'accept', '模拟验收：虚构交付通过预设检查。', decision['quote'],
                                    'simulation', rid, self.timestamp(e['end']))
            # Scope is explicit, even if memberships were edited while the demonstration ran.
            conn.execute('INSERT OR REPLACE INTO project_evidence_scope VALUES (?,?)', ('ev-'+rid,s['project']))
            for stage, message in [('capture',f'{s["name"]} 使用 {e["tool"]} / {e["model"]}'),
                                   ('result',f'{e["title"]}：{result}；输入 {e["prompt"]} / 输出 {e["completion"]} Token'),
                                   ('artifact','虚构产物：'+e['scenario']['artifact'])]:
                conn.execute('INSERT OR IGNORE INTO events VALUES (?,?,?,?,?,?)',
                    (rid+'-'+stage,s['id'],rid,'simulation_'+stage,message,self.timestamp(e['end'])))
        # Never contact a model provider, including when the real workspace uses an LLM.
        self.evaluate(s['id'], force_offline=True)

    def snapshot(self):
        with self.lock:
            elapsed = self.elapsed()
            done = [e for e in self.plan if e['id'] in self.finished]
            people = []
            for s in STUDENTS:
                events = [e for e in self.plan if e['student']['id']==s['id']]
                active = next((e for e in events if e['start'] <= elapsed < e['end']), None)
                previous = [e for e in done if e['student']['id']==s['id']]
                last = previous[-1] if previous else None
                event = active or last or events[0]
                phase = -1
                if active:
                    age = elapsed-active['start']
                    phase = 0 if age<6 else 1 if age<8 else 2 if age<17 else 3 if age<22 else 4
                states = ['编写请求 / 准备数据','提交到网关' if event['channel']!='local' else '启动本地工具',
                          '模型处理中' if event['channel']=='model' else '合成音频' if event['channel']=='tts' else '运行脚本',
                          '检查输出 / 运行测试','复核结果 / 归档']
                status = states[phase] if phase>=0 else ('本轮收尾' if elapsed>=DURATION else '修复问题 / 准备重试' if last and last['failure'] else '本地编码 / 阅读结果')
                people.append(dict(task_id=s['id'],name=s['name'],project_id=s['project'],
                    status=status, phase=phase, tool=event['tool'],model=event['model'],
                    title=event['title'],request_id=active['id'] if active else None,
                    directory=event['directory'],channel=event['channel'],
                    requests=len(previous),tokens=sum(e['prompt']+e['completion'] for e in previous),
                    last_activity=self.timestamp(min(elapsed,event['end'])),online=elapsed<DURATION and not self.error))
            return dict(enabled=True,run_id=self.run_id,duration_seconds=DURATION,elapsed_seconds=int(elapsed),
                remaining_seconds=max(0,DURATION-int(elapsed)),running=elapsed<DURATION and not self.error,
                completed=len(done),total=len(self.plan),failures=sum(bool(e['failure']) for e in done),
                tts_characters=sum(e['chars'] for e in done),students=people,error=self.error,
                started_at=self.timestamp(0),revision=f'{len(done)}-{int(elapsed)//2}',
                recent=[dict(id=e['id'],student=e['student']['name'],task_id=e['student']['id'],
                    project_id=e['student']['project'],title=e['title'],model=e['model'],
                    status='failed' if e['failure'] else 'accepted' if e['delivery'] else 'completed',
                    timestamp=self.timestamp(e['end'])) for e in done[-8:][::-1]])

    def _worker(self):
        while not self.stop_event.is_set():
            try:
                self.tick()
                if self.elapsed() >= DURATION:
                    break
            except Exception:
                self.app.logger.exception('Classroom simulation failed')
                self.error = '模拟运行异常，已保留本轮记录。请重新启动服务。'
                break
            self.stop_event.wait(.5)

    def close(self):
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=5)


def install_simulation(app, db, lock, evaluate, clock=time.monotonic, background=True):
    simulation = ClassroomSimulation(app, db, lock, evaluate, clock, background)
    app.extensions['simulation'] = simulation

    @app.before_request
    def keep_simulation_local():
        # Explicit administrator probes are allowed; simulated student traffic stays local.
        if request.path.startswith('/v1/'):
            return jsonify(error='当前为自动模拟工作空间，模型调用由本地模拟产生。'), 409
        if request.path == '/api/reset' and request.method == 'POST':
            return jsonify(error='连续模拟运行期间不能清空账本；重新启动服务会创建新的30分钟模拟。'), 409

    return simulation
