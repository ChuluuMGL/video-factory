"""Short-drama reducer and durable, readback-verified Base writeback."""
from dataclasses import replace
import json
import re
import time

from .feishu_bridge import meta, plain_text, save, select_text
from .feishu_client import resource
from .runtime_store import RuntimeFault, fingerprint, identifier
from .short_drama_feishu import (
    DECISION_APPROVED, DECISION_PENDING, DECISION_REJECTED, DECISION_STALE,
    STAGE_IDS, GateReviewEvent, ShortDramaFeishuError, ShortDramaTaskState,
    build_feishu_writeback_patch, evaluate_gate_transition, export_feishu_bitable_schema,
)

TASK_NAMES = {'task': '任务编号', 'sku_id': 'SKU编号', 'script': '剧本与镜头摘要', 'source_revision': '当前审核版本'}
NAMES = {**TASK_NAMES, 'stage': '审核阶段', 'status': '审核结论', 'feedback': '审核意见',
         'fingerprint': '复审指纹', 'bundle': '审片档案HTML', 'media': '原生音视频附件'}
REVIEW = ('stage', 'status', 'source_revision', 'fingerprint', 'feedback')
CONTENT = ('script', 'bundle', 'media')


def verify_table(client, base, table, spec):
    fields = client.fields(base, table)
    ids = {}
    for wanted in spec['fields']:
        name = wanted['field_name']
        matches = [f for f in fields if f.get('field_name') == name]
        if len(matches) != 1 or matches[0].get('type') != wanted['type']:
            raise RuntimeFault('FEISHU_NATIVE_SCHEMA_CHANGED')
        field = matches[0]
        if field.get('is_primary') is False and name == spec['primary_key']:
            raise RuntimeFault('FEISHU_NATIVE_SCHEMA_CHANGED')
        if wanted['type'] == 3:
            options = [x['name'] for x in wanted['property']['options']]
            actual = [x.get('name') for x in field.get('property', {}).get('options', [])]
            if sorted(actual) != sorted(options):
                raise RuntimeFault('FEISHU_NATIVE_SCHEMA_CHANGED')
        ids[name] = resource(field.get('field_id'), 'fld')
    if len(set(ids.values())) != len(ids):
        raise RuntimeFault('FEISHU_NATIVE_SCHEMA_CHANGED')
    return ids


def task_schema(client, binding):
    spec = export_feishu_bitable_schema()['tables'][-1]
    ids = verify_table(client, binding['base_token'], binding['table_id'], spec)
    mapping = {k: ids[v] for k, v in NAMES.items()}
    if any(mapping[k] != binding['fields'][k] for k in TASK_NAMES):
        raise RuntimeFault('FEISHU_NATIVE_SCHEMA_CHANGED')
    return mapping, dict(NAMES)


def reduce_action(action, config):
    # Keep only changed field IDs plus the single-select decision transition.
    result = {'record_id': action['record_id'], 'action': action.get('action')}
    for side in ('before_value', 'after_value'):
        result[side] = []
        for item in action.get(side, []):
            fid = item.get('field_id')
            if fid in config['fields'].values():
                value = item.get('field_value') if fid == config['fields']['status'] else None
                result[side].append({'field_id': fid, 'field_value': value})
    return result


def row_key(project, rid):
    return 'short-drama:row:' + identifier(project) + ':' + resource(rid, 'rec')


def snapshot(fields):
    values = {}
    for key in (*TASK_NAMES, *REVIEW):
        value = fields.get(NAMES[key])
        read = select_text if key in ('stage', 'status') else plain_text
        values[key] = read(value) if value else ''
    # Attachment download URLs can expire; bind reviews to immutable file tokens.
    for key in ('media', 'bundle'):
        values[key] = [item['file_token'] for item in fields.get(NAMES[key]) or []]
    return values


def consume(store, project, config, binding, header, operator, actions, client):
    from .feishu_native_review import _changed, review_key
    try:
        timestamp = int(header['create_time'])
        if timestamp <= 0: raise ValueError()
    except (KeyError, TypeError, ValueError):
        raise RuntimeFault('SHORT_DRAMA_EVENT_TIME_REQUIRED') from None
    results = []
    base, table = binding['base_token'], binding['table_id']
    live, _ = task_schema(client, binding)
    if live != config['fields']:
        raise RuntimeFault('FEISHU_NATIVE_SCHEMA_CHANGED')
    for action in actions:
        if action.get('action') not in ('record_added', 'record_edited'):
            continue
        rid = resource(action['record_id'], 'rec')
        key = row_key(project, rid)
        seen = review_key(project, header['event_id'], rid)
        changed = {v['field_id'] for side in ('before_value', 'after_value') for v in action.get(side, [])}
        mapping = config['fields']
        with store.connect() as db:
            old = meta(db, key)
            if meta(db, seen):
                results.append('replayed')
                continue
        content_edit = bool(changed.intersection(mapping[k] for k in CONTENT))
        decision_edit = mapping['status'] in changed
        if old and not (content_edit or decision_edit):
            continue
        if operator not in set(binding['submitters']) | set(binding['reviewers']):
            raise RuntimeFault('FEISHU_TENANT_OR_ROLE_DENIED')
        row = snapshot(client.record(base, table, rid)['fields'])
        content = fingerprint([row[k] for k in CONTENT])
        if not old:
            if operator not in binding['submitters'] or any(row[k] for k in REVIEW if k != 'feedback'):
                raise RuntimeFault('SHORT_DRAMA_NEW_ROW_REQUIRES_SUBMITTER')
            if not row['task'] or not row['sku_id']:
                continue  # Grid entry can arrive one cell at a time.
            state = ShortDramaTaskState(task_id=row['task'], sku_id=row['sku_id'])
            patch = build_feishu_writeback_patch(state)
        else:
            state = ShortDramaTaskState.from_dict(old['state'])
            if (state.task_id, state.sku_id) != (row['task'], row['sku_id']):
                raise RuntimeFault('SHORT_DRAMA_IDENTITY_CHANGED')
            if old.get('pending'):
                raise RuntimeFault('FEISHU_NATIVE_WRITEBACK_PENDING')
            if timestamp <= old['after_ms']:
                raise RuntimeFault('SHORT_DRAMA_EVENT_STALE')
            baseline = build_feishu_writeback_patch(state)
            for k in ('stage', 'source_revision', 'fingerprint'):
                if row[k] != baseline[NAMES[k]]:
                    raise RuntimeFault('SHORT_DRAMA_REVIEW_TARGET_CHANGED')
            if content != old['content']:
                if not content_edit or operator not in binding['submitters']:
                    raise RuntimeFault('SHORT_DRAMA_CONTENT_CHANGED')
                # A new script invalidates everything. Replaced stage attachments reopen
                # the current gate (or final acceptance after completion).
                reopened = STAGE_IDS[0] if row['script'] != old['last_remote']['script'] else (
                    state.current_stage if state.current_stage in STAGE_IDS else STAGE_IDS[-1])
                event = GateReviewEvent('upstream_revision', reopened, operator,
                                        tuple(binding['submitters']), state.revision, row['feedback'])
            elif decision_edit:
                status_field = next((f for f in client.fields(base, table) if f.get('field_id') == mapping['status']), {})
                options = {o['id']: o['name'] for o in status_field.get('property', {}).get('options', [])}
                change = _changed(action, mapping['status'], options)
                if not change or change[1] not in (DECISION_APPROVED, DECISION_REJECTED):
                    continue
                if (change[1] != row['status'] or change[0] != state.decision or
                        state.current_stage not in STAGE_IDS or change[0] not in (DECISION_PENDING, DECISION_STALE, DECISION_REJECTED)):
                    raise RuntimeFault('SHORT_DRAMA_REVIEW_TARGET_CHANGED')
                if row['status'] == DECISION_REJECTED and not row['feedback'].strip():
                    raise RuntimeFault('FEISHU_REVIEW_FEEDBACK_REQUIRED')
                members = binding['video_reviewers' if state.current_stage in STAGE_IDS[-2:] else 'script_reviewers']
                event = GateReviewEvent('approve' if row['status'] == DECISION_APPROVED else 'reject',
                                        state.current_stage, operator, tuple(members), state.revision, row['feedback'])
            else:
                continue
            try:
                state, patch = evaluate_gate_transition(state, event)
            except ShortDramaFeishuError as err:
                # Undo a denied employee decision so the next authorized review
                # can be expressed as a new change. Never grant prerequisites.
                if event.action not in ('approve', 'reject'):
                    raise RuntimeFault(err.code) from None
                patch = build_feishu_writeback_patch(state)
                results.append({'denied': err.code})
        with store.connect() as db:
            if meta(db, seen):
                continue
            if (meta(db, key) != old or meta(db, 'feishu:binding:'+project) != binding
                    or meta(db, 'native:config:'+project) != config):
                raise RuntimeFault('FEISHU_REVIEW_BINDING_CHANGED')
            pending = {'before': row, 'patch': patch, 'status': 'pending', 'config': fingerprint(config)}
            save(db, key, {'state': state.to_dict(), 'content': content, 'pending': pending, 'after_ms': timestamp})
            save(db, seen, {'stage': state.current_stage, 'revision': state.revision})
            store.audit(db, 'feishu:'+operator, 'short_drama_gate_queued', project)
        results.append(state.current_stage)
    return {'project': project, 'reviewed': results, 'provider_requests': 0}


def flush_gate(store, project, native, config, authorization):
    prefix = 'short-drama:row:' + identifier(project) + ':'
    with store.connect() as db:
        authorization(db)
        if native.results.context(db, project) != config['context'] or meta(db, 'native:config:'+project) != config:
            raise RuntimeFault('FEISHU_REVIEW_BINDING_CHANGED')
        rows = db.execute("SELECT key,value FROM meta WHERE substr(key,1,?)=? ORDER BY key",
                          (len(prefix), prefix)).fetchall()
    needs_reconciliation = False
    for entry in rows:
        key, row = entry['key'], json.loads(entry['value'])
        pending = row.get('pending')
        if not pending: continue
        if pending['config'] != fingerprint(config):
            raise RuntimeFault('FEISHU_REVIEW_BINDING_CHANGED')
        context = config['context']
        client = native.client(context)
        dest = (context['target']['base_token'], context['target']['table_id'], key[len(prefix):])
        patch = pending['patch']
        before = pending['before']
        def matches(fields):
            view = snapshot(fields)
            for k in view:
                if view[k] != patch.get(NAMES[k], before[k]):
                    return False
            return all(fields.get(k) == patch[k] for k in ('累计折算费用(元)', '费用上限(元)') if k in patch)
        live, _ = task_schema(client, context['target'])
        if live != config['fields']:
            raise RuntimeFault('FEISHU_NATIVE_SCHEMA_CHANGED')
        fields = client.record(*dest)['fields']
        if not matches(fields):
            if snapshot(fields) != before or pending['status'] != 'pending':
                needs_reconciliation = True
                continue
            with store.connect() as db:
                authorization(db)
                if (meta(db, key) != row or meta(db, 'native:config:'+project) != config
                        or native.results.context(db, project) != context):
                    raise RuntimeFault('FEISHU_REVIEW_BINDING_CHANGED')
                pending['status'] = 'in_flight'
                save(db, key, row)
            client.update_record(*dest, patch)
            if not matches(client.record(*dest)['fields']):
                return {'status': 'reconciliation_required', 'automatic_resubmit': False}
        with store.connect() as db:
            authorization(db)
            if meta(db, key) != row or meta(db, 'native:config:'+project) != config:
                raise RuntimeFault('FEISHU_REVIEW_BINDING_CHANGED')
            row['last_remote'] = {k: patch.get(NAMES[k], v) for k, v in before.items()}
            row['after_ms'] = max(row['after_ms'], time.time_ns() // 1_000_000)
            row['pending'] = None
            save(db, key, row)
        return {'status': 'synced', 'provider_requests': 0}
    if needs_reconciliation:
        return {'status': 'reconciliation_required', 'automatic_resubmit': False}
    return {'status': 'idle', 'provider_requests': 0}


def record_evidence(store, admin, project, rid, revision, stage, action, *, digest='', cost=None):
    """Authenticated host-only evidence. No provider submission is performed."""
    key = row_key(project, rid)
    with store.connect() as db:
        actor = store.authorize(db, admin, 'admin')
        row = meta(db, key)
        if not row or row['pending']: raise RuntimeFault('SHORT_DRAMA_SYNCED_ROW_REQUIRED')
        state = ShortDramaTaskState.from_dict(row['state'])
        if state.revision != revision or state.current_stage != stage:
            raise RuntimeFault('SHORT_DRAMA_REVIEW_TARGET_CHANGED')
        if action == 'lock-scale' and stage == STAGE_IDS[2]:
            state = replace(state, scale_lineup_locked=True)
        elif action == 'verify-bundle' and stage == STAGE_IDS[-1] and re.fullmatch('[a-f0-9]{64}', digest):
            state = replace(state, audit_sheets_verified=True, bundle_sha256=digest)
        elif action in ('authorize_billing', 'approve_pilot') and stage == STAGE_IDS[4]:
            if action == 'authorize_billing' and (cost is None or not 0 < cost <= state.budget_cap_cny):
                raise RuntimeFault('SHORT_DRAMA_POSITIVE_QUOTE_REQUIRED')
            event = GateReviewEvent(action, stage, actor, (actor,), revision, projected_cost_cny=cost)
            state, _ = evaluate_gate_transition(state, event)
        else:
            raise RuntimeFault('SHORT_DRAMA_INVALID_EVIDENCE')
        # A bundle digest modifies the remote fingerprint; publish via the same journal.
        before = row['last_remote']
        patch = build_feishu_writeback_patch(state)
        config = meta(db, 'native:config:'+project)
        row.update(state=state.to_dict(), pending={'before': before, 'patch': patch, 'status': 'pending',
                                                   'config': fingerprint(config)})
        save(db, key, row)
        store.audit(db, actor, 'short_drama_'+action, project)
    return {'stage': stage, 'revision': revision, 'provider_requests': 0}
