import copy,json,os,sys,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

STAGED=Path(__file__).resolve().parents[1]
REPO=Path(os.environ.get('STUDIO_TEST_SOURCE',str(STAGED)))
sys.path[:0]=[str(STAGED),str(REPO)]
import pipeline as P
import slides as S
import blocks as B
import render as R
import studio

class Job:
    def __init__(self):self.logs=[]
    def log(self,msg):self.logs.append(msg)

class SourceReferenceTests(unittest.TestCase):
    script='スライド1\n題名\n副題\n\nスライド2\n要望の違いを確かめます。'
    conn=SimpleNamespace(model='fake',describe=lambda:'fake')
    def run_fake(self,inputs,merge=False):
        seen=[]
        def llm(conn,system,user,**kwargs):
            seen.append((system,user))
            return '【修正版まとめ】\n【最終判定】修正不要' if system=='06_review.txt' else self.script
        with patch.object(P,'call_llm',side_effect=llm),patch.object(P,'load_prompt',side_effect=lambda f:f),patch.object(P,'dialogue_prompt',return_value='07_dialogue.txt'):
            if merge:P.run_pipeline_merge(inputs,inputs[0].parent/'merged','merged',self.conn,log=lambda _:None)
            else:P.run_pipeline(inputs[0],self.conn,log=lambda _:None)
        return seen
    def test_single_final_review_dialogue_receive_original_goal(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'継続的な関係構築.txt';p.write_text('原資料の目的：長期的な信頼を築く。',encoding='utf-8')
            seen=self.run_fake([p])
        for stage in ('05_final.txt','06_review.txt','07_dialogue.txt'):
            user=next(u for s,u in seen if s==stage)
            self.assertIn('原資料の目的：長期的な信頼を築く。',user)
            self.assertIn('【編集・レビュー対象の台本】',user)
            self.assertIn('要望の違いを確かめます。',user)
    def test_merged_final_and_review_keep_both_sources(self):
        with tempfile.TemporaryDirectory() as d:
            ps=[Path(d)/'a.txt',Path(d)/'b.txt']
            for p,t in zip(ps,['原資料Aの目的','原資料Bの条件']):p.write_text(t,encoding='utf-8')
            seen=self.run_fake(ps,merge=True)
        for stage in ('05_final.txt','06_review.txt','07_dialogue.txt'):
            user=next(u for s,u in seen if s==stage)
            self.assertIn('原資料Aの目的',user);self.assertIn('原資料Bの条件',user)

class OpeningTests(unittest.TestCase):
    def test_original_32_second_blank_is_a_generation_error(self):
        fixture=Path(__file__).with_name('fixtures')/'later_opening.json'
        data=json.loads(fixture.read_text(encoding='utf-8'))
        rep=S.Report()
        original={'version':2,'slides':[copy.deepcopy(data['slide'])]}
        S.normalize(original,S.parse_script(data['script']),{},rep,True,4,
                    estimate_errors=False,quality_targets={10})
        self.assertTrue(any('スライド10・開始' in e and '文5' in e for e in rep.errors),rep.errors)
        self.assertFalse(any('スライド3・開始' in e for e in rep.errors))
    def test_legacy_rebuild_warns_without_retiming(self):
        sl={'n':10,'blocks':[{'kind':'hero','text':'目安','line':5}]}
        rep=S.Report();S.check_opening(sl,rep)
        self.assertEqual(rep.errors,[]);self.assertEqual(len(rep.warnings),1)
        self.assertEqual(sl['blocks'][0]['line'],5)
    def test_image_and_heading_do_not_satisfy_opening(self):
        sl={'n':3,'titleLine':1,'image':{'line':None},'blocks':[{'kind':'hero','text':'本文','line':3}]}
        rep=S.Report();S.check_opening(sl,rep,strict=True)
        self.assertEqual(len(rep.errors),1)
    def test_intro_question_is_accepted(self):
        sl={'n':3,'blocks':[{'kind':'hero','text':'何を話そう？','line':1}]}
        rep=S.Report();S.check_opening(sl,rep,strict=True)
        self.assertFalse(rep.errors)

class SeatingTests(unittest.TestCase):
    def block(self):return {'kind':'seating','items':[{'heading':h,'body':b,'line':i} for i,(h,b) in enumerate([('対面','向かい合う'),('並列','隣り合う'),('L字法','角を挟む')],1)]}
    def test_seating_is_in_schema_and_plan(self):
        self.assertIn('seating',S.json_schema()['properties']['slides']['items']['properties']['blocks']['items']['properties']['kind']['enum'])
        sl={'n':1,'type':'content','title':'座る位置','blocks':[self.block()]}
        plan=R.plan_slide(sl)
        self.assertEqual([x['line'] for x in plan if x['key'].startswith('b')],[1,2,3])
    def test_diagram_uses_distinct_top_down_positions(self):
        html=R.seating_html(self.block(),'b0',lambda key:f' data-test="{key}"')
        self.assertEqual(html.count('<svg '),3)
        self.assertEqual(html.count('の座席配置'),3)
        self.assertIn('M265 184 V220 H202',html)
        self.assertNotIn('<img',html)
    def test_ambiguous_or_reordered_labels_are_rejected(self):
        b=self.block();b['items'][2]['heading']='正面'
        rep=S.Report();S._check_block(7,0,b,rep,{})
        self.assertTrue(rep.errors)
    def test_actual_l_shaped_explanation_requires_a_diagram(self):
        self.assertTrue(S.needs_seating_diagram({'sentences':['テーブルの角を挟んで座るL字法です。']}))
        self.assertFalse(S.needs_seating_diagram({'sentences':['相手の話す速さに合わせます。']}))

class ReadingTests(unittest.TestCase):
    def test_tts_only_checks_new_audio_and_keeps_saved_audio_on_check_failure(self):
        body={'dir':'project','name':'name','script':'script'}
        before=[{'n':1,'kind':'narration','done':True},{'n':2,'kind':'dialogue','done':False}]
        with patch.object(studio.TT,'settings',return_value={'autoReadCheck':True}),patch.object(studio.TT,'status',return_value=before),patch.object(studio.TT,'generate',return_value=Path('video_export')),patch.object(studio,'run_read_check',side_effect=ValueError('一時的な確認失敗')) as check:
            result=studio.run_tts(Job(),body)
        self.assertEqual(check.call_args.args[1]['only'],[2])
        self.assertEqual(result['exportDir'],'video_export')
        self.assertEqual(result['readCheck']['failed'],1)
    def test_check_failure_is_recorded_as_unchecked_not_ok(self):
        with tempfile.TemporaryDirectory() as d:
            audio=Path(d)/'a.mp3';audio.write_bytes(b'fixture')
            item={'n':7,'kind':'narration','audio':str(audio),'text':'角を挟みます。'}
            saved=[]
            with patch.object(studio.TT,'project_paths',return_value=(Path(d),None,None)),patch.object(studio.TT,'status',return_value=[item]),patch.object(studio.RC,'load',return_value={}),patch.object(studio.RC,'save',side_effect=lambda p,x:saved.append(copy.deepcopy(x))),patch.object(studio.RC,'check_audio',side_effect=studio.RC.CheckError('接続失敗')):
                job=Job();result=studio.run_read_check(job,{'dir':d,'name':'x','script':'x'})
            self.assertEqual(result,{'found':0,'checked':0,'failed':1})
            self.assertEqual(saved[-1]['7']['error'],'接続失敗')
            self.assertNotIn('問題なし','\n'.join(job.logs))
    def test_dialogue_checks_spoken_words_without_reading_speaker_labels(self):
        with tempfile.TemporaryDirectory() as d:
            audio=Path(d)/'a.mp3';audio.write_bytes(b'fixture')
            item={'n':9,'kind':'dialogue','audio':str(audio),'text':'[対話]\n支援者：確認しましょう。\n本人：試験の日を調べます。'}
            with patch.object(studio.TT,'project_paths',return_value=(Path(d),None,None)),patch.object(studio.TT,'status',return_value=[item]),patch.object(studio.RC,'load',return_value={}),patch.object(studio.RC,'save'),patch.object(studio.RC,'check_audio',return_value=[]) as check:
                result=studio.run_read_check(Job(),{'dir':d,'name':'x','script':'x'})
            self.assertEqual(result['checked'],1)
            self.assertEqual(check.call_args.args[1],'確認しましょう。\n試験の日を調べます。')
            self.assertNotIn('支援者',check.call_args.args[2])

if __name__=='__main__':unittest.main()
