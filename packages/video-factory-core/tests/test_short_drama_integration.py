"""Synthetic Setup, SDK queue, writeback, host media and music contracts."""
import copy
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import test_feishu_provision as provision
from video_factory.feishu_bridge import meta, save, target
from video_factory.feishu_native_review import NativeReview, EVENT_TYPE
from video_factory.feishu_native_sync import NativeSync
from video_factory.runtime_store import RuntimeFault, fingerprint
from video_factory.short_drama_feishu import STAGE_IDS, plan_bgm_track
from video_factory.short_drama_music import render
from video_factory.short_drama_native import NAMES, row_key, record_evidence
from video_factory.workbench_writeback import flush


class Remote(provision.Remote):
    subscribed = False

    def create_table(self, base, name, fields):
        tid = 'tblDrama'+str(len(self.tables))
        self.tables[tid] = copy.deepcopy(fields)
        for i, field in enumerate(self.tables[tid]):
            field.update(field_id=f'fldSynthetic{i}', is_primary=i == 0)
            for j, opt in enumerate(field.get('property', {}).get('options', [])):
                opt['id'] = f'optSynthetic{j}'
        return self.done('table', {'table_id': tid})

    def subscribe_base(self, base): self.subscribed = True
    def base_subscription_status(self, base): return self.subscribed
    def update_record(self, base, table, rid, fields): self.rows[rid]['fields'].update(fields)


class GateRoundTrip(unittest.TestCase):
    setUp = provision.ProvisionTests.setUp
    tearDown = provision.ProvisionTests.tearDown
    project = 'new_brand'
    rid = 'recSynthetic'

    def configure(self):
        self.remote = Remote()
        self.draft['workflow'] = 'short-drama'
        self.apply = lambda: self.service.apply(self.admin, self.draft, 'synthetic-token',
            self.service.prepare(self.admin, self.draft, 'synthetic-token')['plan_sha256'])
        result = self.apply()
        self.assertEqual(len(result['table_ids']), 3)
        self.assertEqual(self.apply()['feishu_writes'], 0)
        with self.store.connect() as db:
            binding = meta(db, 'feishu:binding:'+self.project)
        self.base, self.table = binding['base_token'], binding['table_id']
        self.native = NativeSync(self.store, b'')
        self.native.client = lambda _: self.remote
        self.native.results.context = lambda db, project: {'target': target(binding), 'project':project,
                                                           'app_profile': {'app_id':'cli_synthetic'}}
        self.native.enable(self.admin, self.project, self.native.prepare(self.admin, self.project)['plan_sha256'])
        with self.store.connect() as db:
            self.config = meta(db, 'native:config:'+self.project)
        self.remote.rows[self.rid] = {'fields': {'任务编号':'task-A', 'SKU编号':'sku-A','剧本与镜头摘要':'Synthetic story'}}
        self.tick = time.time_ns() // 1000000
        self.queue = NativeReview(self.store, client_factory=lambda _: self.remote)
        self.event('record_added', 'ou_owner')
        self.commit()

    def commit(self):
        return flush(self.store, self.project, self.native, self.config, lambda db:self.store.authorize(db,self.admin,'admin'))

    @property
    def fields(self):
        return self.remote.rows[self.rid]['fields']

    def event(self, kind, who, key=None, value=None):
        self.tick = max(self.tick + 1, time.time_ns() // 1000000 + 10)
        action = {'record_id': self.rid, 'action':kind}
        if key:
            fid = self.config['fields'][key]
            name = NAMES[key]
            action.update(before_value=[{'field_id':fid,'field_value':json.dumps(self.fields.get(name))}],
                          after_value=[{'field_id':fid,'field_value':json.dumps(value)}])
            self.fields[name] = value
        self.last = {'schema':'2.0','header':{'event_type': EVENT_TYPE,'event_id':'evt'+str(self.tick),
                     'tenant_key':'fixture_tenant','app_id':'cli_synthetic','create_time':str(self.tick)},
                     'event':{'file_type':'bitable','file_token':self.base,'table_id':self.table,
                              'operator_id':{'open_id':who},'action_list':[action]}}
        self.queue.enqueue_verified(self.project, self.last)
        return self.queue.process_one(self.project)

    def decision(self, who, value='通过'):
        result = self.event('record_edited', who, 'status', value)
        self.assertEqual(result['status'],'processed')
        self.assertEqual(self.commit()['status'],'synced')
        return result['result']['reviewed']

    def test_six_gates_require_independent_evidence_and_replay_is_free(self):
        self.configure()
        self.assertEqual(self.fields['当前审核版本'],'r1')
        self.decision('ou_owner'); self.decision('ou_owner')
        self.assertIn({'denied':'SHORT_DRAMA_SCALE_LINEUP_REQUIRED'},self.decision('ou_owner'))
        def evidence(stage, action, **kwargs):
            record_evidence(self.store,self.admin,self.project,self.rid,1,STAGE_IDS[stage],action,**kwargs)
            self.commit()
        evidence(2,'lock-scale')
        self.decision('ou_owner'); self.decision('ou_owner')
        self.assertIn({'denied':'SHORT_DRAMA_BILLING_NOT_AUTHORIZED'},self.decision('ou_video'))
        evidence(4,'authorize_billing',cost=3)
        self.assertIn({'denied':'SHORT_DRAMA_PILOT_NOT_APPROVED'}, self.decision('ou_video'))
        evidence(4,'approve_pilot')
        self.decision('ou_video')
        evidence(5,'verify-bundle',digest='a'*64)
        self.decision('ou_video')
        self.assertEqual(self.fields['审核阶段'],'已签收成片')
        from video_factory.dispatch import dispatch_with_results
        with patch('video_factory.dispatch.authorize'), patch('video_factory.feishu_native_sync.NativeSync', return_value=self.native), \
                patch('video_factory.dispatch.dispatch_one', side_effect=AssertionError('unexpected paid dispatcher')):
            dispatch = dispatch_with_results(self.store,'synthetic',self.project,b'',self.root)
            self.assertEqual(dispatch['provider_requests'], 0)
        self.assertTrue(self.queue.enqueue_verified(self.project,self.last)['replayed'])
        self.assertEqual(self.queue.process_one(self.project)['status'],'idle')
        self.assertEqual(self.remote.writes,['base','table','table','table'])
        self.event('record_edited','ou_owner','script','Revised script')
        self.commit()
        self.assertEqual(self.fields['审核结论'],'失效待重审')
        self.assertEqual(self.fields['当前审核版本'],'r2')
        with self.store.connect() as db:
            self.assertFalse(meta(db,row_key(self.project,self.rid))['state']['billing_authorized'])

    def test_wrong_role_stale_version_and_lost_response(self):
        self.configure()
        self.assertIn({'denied':'SHORT_DRAMA_UNAUTHORIZED_REVIEWER'},self.decision('ou_video'))
        self.assertIn({'denied':'SHORT_DRAMA_REJECTION_NEEDS_FEEDBACK'}, self.decision('ou_owner','退回修改'))
        self.assertEqual(self.fields['审核结论'],'待审核')
        self.fields['审核意见'] = 'Revise the opening.'
        self.event('record_edited','ou_owner','status','退回修改')
        update = self.remote.update_record
        def lost(*args):
            update(*args)
            raise OSError()
        with patch.object(self.remote, 'update_record', side_effect=lost) as send:
            with self.assertRaises(OSError): self.commit()
            self.assertEqual(self.commit()['status'],'synced')
            self.assertEqual(send.call_count,1)
        self.fields['当前审核版本']='r1'
        self.assertEqual(self.event('record_edited','ou_owner','status','通过')['status'],'denied')

    def test_new_row_accepts_default_stage_and_linked_sku_but_blocks_forged_approval(self):
        self.configure()
        # Provisioned task table puts Formula 任务编号 (type 20 = [自动编号]) as Column 1,
        # backed by hidden Auto Number (1005) 自动编号, and links SKU编号 (18) to brand_sku_assets.
        self.assertEqual(self.remote.tables[self.table][0]['field_name'], '任务编号')
        self.assertEqual(self.remote.tables[self.table][0]['type'], 20)
        task_fields = {f['field_name']: f for f in self.remote.tables[self.table]}
        self.assertEqual(task_fields['自动编号']['type'], 1005)
        self.assertEqual(task_fields['SKU编号']['type'], 18)
        self.assertIn('待审视频', task_fields)
        # Feishu API can return a Formula dict on 任务编号 and record_ids-only link on SKU编号;
        # resolve the canonical SKU编号 from the linked brand_sku_assets table.
        self.remote.rows['recSku02'] = {'fields': {'SKU编号': 'SKU-SYNTH-02'}}
        self.rid = 'recSyntheticLinked'
        self.remote.rows[self.rid] = {
            'fields': {
                '任务编号': [{'number': 'SD-20261212-002', 'sequence': '2'}],
                'SKU编号': {'link_record_ids': ['recSku02']},
                '审核阶段': '第 1 关：定剧本',
                '审核结论': '待审核',
                '创意Brief': 'Synthetic brief focusing on tactile macro opening.',
                '脚本模型': 'DeepSeek',
            }
        }
        result = self.event('record_added', 'ou_owner')
        self.assertEqual(result['status'], 'processed')
        self.assertEqual(self.commit()['status'], 'synced')
        self.assertEqual(self.fields['当前审核版本'], 'r1')
        self.assertTrue(self.fields['复审指纹'])
        with self.store.connect() as db:
            saved_state = meta(db, row_key(self.project, self.rid))['state']
        self.assertEqual(saved_state['sku_id'], 'SKU-SYNTH-02')

        # Also verify list-of-dicts link form with record_ids and no text.
        self.rid = 'recSyntheticLinkedList'
        self.remote.rows[self.rid] = {
            'fields': {
                '任务编号': 'SD-20261212-002B',
                'SKU编号': [{'record_ids': ['recSku02']}],
                '审核阶段': '第 1 关：定剧本',
                '审核结论': '待审核',
            }
        }
        self.assertEqual(self.event('record_added', 'ou_owner')['status'], 'processed')
        self.assertEqual(self.commit()['status'], 'synced')

        # Forged pre-approved row on insert must still be denied.
        self.rid = 'recSyntheticForged'
        self.remote.rows[self.rid] = {
            'fields': {
                '任务编号': 'SD-20261212-003',
                'SKU编号': 'SKU-SYNTH-03',
                '审核阶段': '第 1 关：定剧本',
                '审核结论': '通过',
            }
        }
        self.assertEqual(self.event('record_added', 'ou_owner')['status'], 'denied')

    def test_reject_then_feedback_edit_never_deadlocks_flush_gate(self):
        self.configure()
        self.fields['审核意见'] = 'Initial draft ready.'
        self.event('record_edited', 'ou_owner', 'status', '退回修改')
        # Simulate employee clicking `退回修改` first and appending feedback seconds later
        # before flush_gate runs; flush_gate must not stall or overwrite the employee's comment.
        self.fields['审核意见'] = 'Initial draft ready. Please refine shot C05 scale.'
        self.assertEqual(self.commit()['status'], 'synced')
        self.assertEqual(self.fields['审核结论'], '退回修改')
        self.assertEqual(self.fields['当前审核版本'], 'r2')
        self.assertEqual(self.fields['审核意见'], 'Initial draft ready. Please refine shot C05 scale.')


class HostTools(unittest.TestCase):
    def test_music_plan_authority_override_and_unknown_result(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            req = {'task_id':'synthetic','provider_profile':'elevenlabs_music','target_duration_ms':6000,
                   'commercial_rights_cleared':True,'force_instrumental':True,'estimated_cost_cny':1,
                   'emotional_arc':[{'start_ms':0,'end_ms':6000,'mood':'quiet'}]}
            key = Mock(return_value='synthetic')
            provider = Mock(return_value=b'synthetic instrumental')
            def submit(approval):
                return render(req,root,root/'api',approval,key,{'elevenlabs_music':provider})
            with self.assertRaises(RuntimeFault): submit('unapproved')
            provider.assert_not_called()
            digest = fingerprint(plan_bgm_track(req))
            self.assertEqual(submit(digest),submit(digest))
            provider.assert_called_once()
            provider.side_effect=TimeoutError()
            dest=root/'unknown'
            with self.assertRaises(TimeoutError):
                render(req,root,dest,digest,key,{'elevenlabs_music':provider})
            with self.assertRaises(FileExistsError):
                render(req,root,dest,digest,key,{'elevenlabs_music':provider})
            self.assertEqual(provider.call_count,2)
            (root/'track.wav').write_bytes(b'synthetic-track')
            override = {'task_id':'synthetic','mode':'user_override_bgm','override_audio_path':'track.wav'}
            key.reset_mock()
            self.assertEqual(render(override,root,root/'manual',None,key)['paid_model_calls'],0)
            key.assert_not_called()

    def test_compose_official_wire_format(self):
        from video_factory.short_drama_music import elevenlabs
        opener = Mock()
        from unittest.mock import MagicMock
        response = MagicMock(status=200)
        response.headers.get_content_type.return_value='audio/mpeg'
        response.read.return_value=b'audio'
        opener.open.return_value=MagicMock()
        opener.open.return_value.__enter__.return_value=response
        plan={'target_duration_ms':7000,'emotional_arc':[{'start_ms':0,'end_ms':7000,'mood':'quiet'}]}
        with patch('video_factory.short_drama_music.build_opener',return_value=opener):
            self.assertEqual(elevenlabs(plan,'synthetic'),b'audio')
        request=opener.open.call_args.args[0]
        self.assertEqual(request.host,'api.elevenlabs.io')
        self.assertIs(json.loads(request.data)['force_instrumental'],True)
        self.assertEqual(json.loads(request.data)['music_length_ms'],7000)

    def test_real_synthetic_master_to_review(self):
        try:
            from PIL import Image
            import imageio_ffmpeg
        except ImportError:
            self.skipTest('execution-host optional dependencies; exercised in both local-kernel CI jobs')
        from video_factory.short_drama_sheets import render_sheets
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
            master = root/'fixture.mp4'
            subprocess.run([ffmpeg,'-v','error','-f','lavfi','-i','testsrc2=s=96x128:r=24:d=1',
                            '-c:v','libx264','-threads','1',str(master)],check=True)
            sample = {'frame':12,'roi':[0.1,0.1,0.5,0.5]}
            seq = root/'timeline.json'
            seq.write_text(json.dumps({'sequence':[{'frames':12,'master_start_frame':0},
                           {'frames':12,'master_start_frame':12}],'grade_samples':[sample],'sku_samples':[sample]}))
            manifest = root/'manifest.json'
            manifest.write_text(json.dumps({'task_id':'test','title':'Fixture','current_stage':STAGE_IDS[-1]}))
            out = root/'review'
            receipt = render_sheets(manifest,seq,master,master,out,ffmpeg=ffmpeg)
            html = (out/'review.html').read_bytes()
            self.assertLessEqual(len(html),8*1024*1024)
            self.assertEqual(html.count(b'data:image/jpeg;base64,'),3)
            self.assertEqual(receipt['html_sha256'], hashlib.sha256(html).hexdigest())
            sample.update(reference_frame=0)
            seq.write_text(json.dumps({'sequence':[{'frames':12,'master_start_frame':0},
                           {'frames':12,'master_start_frame':12}],'grade_samples':[sample],'sku_samples':[sample]}))
            single = render_sheets(manifest,seq,master,None,root/'single',ffmpeg=ffmpeg)
            self.assertEqual(len(single['embedded_images']), 3)
            for name in ('cut_boundary_contact_sheet','scene_grade_comparison','sku_color_swatch_strip'):
                with Image.open(out/(name+'.jpg')) as im: im.verify()

    def test_pluggable_deepseek_and_gemini_scriptwriter_contracts(self):
        from unittest.mock import MagicMock
        from video_factory.short_drama_script import (
            call_deepseek,
            call_gemini,
            plan_short_drama_script,
            render_short_drama_script,
        )

        req_ds = {
            'task_id': 'SYNTH-20261212-001',
            'sku_id': 'SKU-SYNTH-01',
            'provider': 'DeepSeek',
            'creative_brief': 'Fast-paced commuter comedy; reveal bottle naturally inside tote bag.',
            'sku_facts': {
                'brand_name': 'Synthetic Lab',
                'product_name': 'Synthetic Vita Tablets',
                'category_and_size': 'Sports nutrition food, 60 tablets',
                'selling_points_and_forbidden_words': 'Amber glass bottle; no medical claims',
            },
            'target_duration_sec': 35,
        }
        plan_ds = plan_short_drama_script(req_ds)
        self.assertEqual(plan_ds['provider'], 'deepseek')
        self.assertEqual(plan_ds['model'], 'deepseek-v4-pro')
        self.assertEqual(plan_ds['paid_model_calls'], 0)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            key = Mock(return_value='synthetic-key')
            provider = Mock(return_value=('# Synthetic Script\nBeat 1: visual hook.', 'req-synth-1'))
            with self.assertRaises(RuntimeFault):
                render_short_drama_script(req_ds, root / 'ds', 'wrong-sha', key, {'deepseek': provider})
            provider.assert_not_called()
            first = render_short_drama_script(req_ds, root / 'ds', plan_ds['plan_sha256'], key, {'deepseek': provider})
            second = render_short_drama_script(req_ds, root / 'ds', plan_ds['plan_sha256'], key, {'deepseek': provider})
            self.assertEqual(first, second)
            self.assertEqual(first['paid_model_calls'], 1)
            provider.assert_called_once()

            provider.side_effect = TimeoutError()
            with self.assertRaises(TimeoutError):
                render_short_drama_script(req_ds, root / 'ds_fail', plan_ds['plan_sha256'], key, {'deepseek': provider})
            with self.assertRaises(FileExistsError):
                render_short_drama_script(req_ds, root / 'ds_fail', plan_ds['plan_sha256'], key, {'deepseek': provider})

        # Verify DeepSeek and Gemini official HTTP wire formats without network calls.
        ds_opener = Mock()
        ds_resp = MagicMock(status=200)
        ds_resp.read.return_value = json.dumps({
            'id': 'chatcmpl-synth',
            'choices': [{'finish_reason': 'stop', 'message': {'content': 'Synthetic DS script'}}],
        }).encode()
        ds_opener.open.return_value = MagicMock()
        ds_opener.open.return_value.__enter__.return_value = ds_resp
        with patch('video_factory.short_drama_script.build_opener', return_value=ds_opener):
            text, rid = call_deepseek(plan_ds, 'synthetic-ds-key')
        self.assertEqual((text, rid), ('Synthetic DS script', 'chatcmpl-synth'))
        ds_req = ds_opener.open.call_args.args[0]
        self.assertEqual(ds_req.host, 'api.deepseek.com')
        self.assertEqual(ds_req.get_header('Authorization'), 'Bearer synthetic-ds-key')
        self.assertEqual(json.loads(ds_req.data)['thinking'], {'type': 'disabled'})

        plan_gm = plan_short_drama_script({**req_ds, 'provider': 'Gemini', 'model': 'gemini-2.5-pro'})
        gm_opener = Mock()
        gm_resp = MagicMock(status=200)
        gm_resp.read.return_value = json.dumps({
            'responseId': 'resp-synth-gm',
            'candidates': [{
                'finishReason': 'STOP',
                'content': {'parts': [
                    {'thought': True, 'text': 'internal reasoning'},
                    {'text': 'Synthetic Gemini script'},
                ]},
            }],
        }).encode()
        gm_opener.open.return_value = MagicMock()
        gm_opener.open.return_value.__enter__.return_value = gm_resp
        with patch('video_factory.short_drama_script.build_opener', return_value=gm_opener):
            g_text, g_rid = call_gemini(plan_gm, 'synthetic-gm-key')
        self.assertEqual((g_text, g_rid), ('Synthetic Gemini script', 'resp-synth-gm'))
        gm_req = gm_opener.open.call_args.args[0]
        self.assertEqual(gm_req.host, 'generativelanguage.googleapis.com')
        self.assertEqual(gm_req.get_header('X-goog-api-key'), 'synthetic-gm-key')

        # Truncated MAX_TOKENS output from Gemini must be rejected, not saved as paid script.
        gm_trunc = MagicMock(status=200)
        gm_trunc.read.return_value = json.dumps({
            'responseId': 'resp-synth-trunc',
            'candidates': [{'finishReason': 'MAX_TOKENS', 'content': {'parts': [{'text': 'Cut off...'}]}}],
        }).encode()
        gm_opener.open.return_value.__enter__.return_value = gm_trunc
        with patch('video_factory.short_drama_script.build_opener', return_value=gm_opener):
            with self.assertRaises(RuntimeFault):
                call_gemini(plan_gm, 'synthetic-gm-key')
