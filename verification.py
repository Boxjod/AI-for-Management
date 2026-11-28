import hashlib
import json
import re
from decimal import Decimal, ROUND_HALF_UP

from engine import valid_quote


QUALITY_CRITERION = 't2-c2'
QUALITY_RATE = re.compile(r'通过率\s*(?:为|[:：])?\s*(\d{1,3}(?:\.\d{1,6})?)\s*[%％]')


def material_version(item):
    fields = ('id', 'task_id', 'title', 'content', 'source', 'origin', 'eligible_text', 'criterion_id', 'quality_rate')
    content = json.dumps([item.get(field) for field in fields], ensure_ascii=False)
    return hashlib.sha256(content.encode()).hexdigest()


def verified_reviews(conn, task_id, usable):
    results = {}
    for row in conn.execute('SELECT * FROM reviews WHERE task_id=? ORDER BY rowid', (task_id,)):
        item = usable.get(row['evidence_id'])
        if (not item or item.get('criterion_id') not in (None, row['criterion_id'])
                or (row['reviewer'] not in ('mentor', 'quality_verifier') and not (row['reviewer'] == 'simulation' and item.get('origin') == 'simulation'))
                or row['material_version'] != material_version(item)):
            continue
        if row['decision'] == 'accept' and (not row['record_ref'] or not valid_quote(item, row['quote'])):
            continue
        by_evidence = results.setdefault(row['criterion_id'], {})
        by_evidence.pop(item['id'], None)
        by_evidence[item['id']] = dict(row)
    return results


def save_review(conn, review_id, item, criterion_id, decision, reason, quote, reviewer, record_ref, created_at):
    version = material_version(item)
    existing = conn.execute('''SELECT * FROM reviews WHERE task_id=? AND criterion_id=? AND evidence_id=?
        ORDER BY rowid DESC LIMIT 1''', (item['task_id'], criterion_id, item['id'])).fetchone()
    fields = dict(decision=decision, reason=reason, quote=quote, reviewer=reviewer, record_ref=record_ref, material_version=version)
    if existing and all(existing[key] == value for key, value in fields.items()):
        return False
    conn.execute('''INSERT INTO reviews
        (id,task_id,criterion_id,decision,reason,evidence_id,quote,snapshot,created_at,reviewer,record_ref,material_version)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?)''',
                 (review_id, item['task_id'], criterion_id, decision, reason, item['id'], quote, item['id'],
                  created_at, reviewer, record_ref, version))
    return True


def submitted_quality_rate(value):
    if not value:
        return None
    if not re.fullmatch(r'[0-9]{1,3}(?:\.[0-9])?', value) or Decimal(value) > 100:
        raise ValueError('实测通过率需为 0 至 100，最多一位小数')
    return str(Decimal(value).quantize(Decimal('0.1')))


def compare_quality_rate(report_text, reported_rate, passed, total):
    actual = (Decimal(passed) * 100 / total).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)
    claims = list(QUALITY_RATE.finditer(report_text))
    if reported_rate is None or len(claims) != 1:
        return False, '', f'请填写实测通过率并附对应报告原文。原始运行记录为 {actual}%。'
    claim = Decimal(reported_rate)
    if claim != Decimal(claims[0].group(1)):
        return False, claims[0].group(), f'填报的 {claim}% 与报告原文不一致。原始运行记录为 {actual}%。'
    if claim != actual:
        return False, claims[0].group(), f'报告的 {claim}% 与原始运行记录的 {actual}% 不一致。'
    return True, claims[0].group(), f'以原始运行记录的 {passed:,} / {total:,} 重算，通过率为 {actual}%。'
