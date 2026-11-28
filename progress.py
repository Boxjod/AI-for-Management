"""Read-only project summaries shared with the Feishu bot."""
import json

from flask import jsonify


def install_progress(app, db, lock, job, now):
    @app.get('/api/progress')
    def progress():
        with lock, db() as conn:
            # Keep all rows in one SQLite read snapshot while assessments are written.
            conn.execute('BEGIN')
            projects = [dict(r) for r in conn.execute('SELECT * FROM projects ORDER BY rowid')]
            members = []
            for row in conn.execute('''SELECT t.id,t.student,a.title,t.due,a.project_id,
                    s.result,s.created_at AS assessed_at
                FROM tasks t JOIN allocations a ON a.task_id=t.id
                LEFT JOIN project_assessments s ON s.task_id=t.id AND s.project_id=a.project_id
                ORDER BY t.id'''):
                member = dict(row)
                result = json.loads(member.pop('result') or 'null')
                member.update(status=result['status'] if result else 'pending',
                              progress=result['progress'] if result else None,
                              engine=result.get('engine') if result else None)
                members.append(member)
            issues = []
            for row in conn.execute('''SELECT s.* FROM project_assessments s JOIN allocations a
                ON a.task_id=s.task_id AND a.project_id=s.project_id'''):
                for issue in json.loads(row['result']).get('issues',[]):
                    issues.append(dict(task_id=row['task_id'],project_id=row['project_id'],title=issue['title'],action=issue['action']))
            for project in projects:
                project['members'] = [m for m in members if m['project_id'] == project['id']]
                project['issues'] = [i for i in issues if i['project_id'] == project['id']]
                project['used'] = conn.execute(
                    'SELECT COALESCE(SUM(tokens),0) FROM usage WHERE project_id=?',
                    (project['id'],)).fetchone()[0]
            running = job['running']
        return jsonify(projects=projects, running=running, server_time=now())
