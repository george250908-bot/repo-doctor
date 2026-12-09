import base64,datetime as dt,tempfile,unittest
from repo_doctor.doctor import score_repo, median, Client
class FakeClient:
 def __init__(self):
  now=dt.datetime.now(dt.timezone.utc); stamp=lambda d:(now-dt.timedelta(days=d)).isoformat().replace('+00:00','Z')
  self.data={
   '/repos/o/r':({'html_url':'https://github.com/o/r','stargazers_count':42,'forks_count':3,'default_branch':'main','pushed_at':stamp(10),'license':{'spdx_id':'MIT'}},200,{}),
   '/repos/o/r/readme':({'content':base64.b64encode(b'# Example\n```python\nprint(1)\n```\nDocs: https://docs.example.org').decode()},200,{}),
   '/repos/o/r/git/trees/main?recursive=1':({'tree':[{'path':'tests/test_core.py','type':'blob'},{'path':'.github/workflows/ci.yml','type':'blob'}]},200,{}),
   '/repos/o/r/stats/contributors':([{'weeks':[{'w':int((now-dt.timedelta(days=30)).timestamp()),'c':10}]}],200,{}),
   '/repos/o/r/pulls?direction=desc&per_page=100&sort=updated&state=closed':([{'created_at':stamp(3),'merged_at':stamp(2)}],200,{}),
   '/repos/o/r/releases?per_page=100':([{'published_at':stamp(10)},{'published_at':stamp(90)}],200,{}),
   '/repos/o/r/issues?direction=desc&per_page=100&sort=created&state=all':([{'url':'https://api.github.com/repos/o/r/issues/1','created_at':stamp(3)}],200,{}),
   '/repos/o/r/issues?per_page=100&state=open':([],200,{})}
 def get(self,path,params=None):
  if params and path.endswith('/issues/comments'):
   now=dt.datetime.now(dt.timezone.utc); stamp=lambda d:(now-dt.timedelta(days=d)).isoformat().replace('+00:00','Z')
   return ([{'issue_url':'https://api.github.com/repos/o/r/issues/1','created_at':stamp(2),'author_association':'MEMBER'}],200,{})
  if params:
   q='&'.join(f'{k}={v}' for k,v in sorted(params.items()));path+='?'+q
  return self.data[path]
class TestScoring(unittest.TestCase):
 def test_standard_median(self):
  self.assertEqual(median([1,3,2]),2)
  self.assertEqual(median([1,4,2,3]),2.5)
  self.assertIsNone(median([]))
 def test_measured_dimensions_are_weighted_and_category_preserved(self):
  x=score_repo(FakeClient(),'o/r','ai-tools')
  self.assertEqual(x['category'],'ai-tools');self.assertIsInstance(x['score'],float)
  self.assertEqual(x['coverage'],8);self.assertEqual(x['coverage_weight'],100)
  self.assertEqual(x['dimensions']['issues']['score'],12)
  self.assertEqual(x['dimensions']['documentation']['score'],6)
  self.assertEqual(x['dimensions']['tests_ci']['score'],10)
  self.assertIn('normalized to 100',x['evidence']['score_formula'])
 def test_no_recent_issues_is_not_scored_as_slow_response(self):
  client=FakeClient();client.data['/repos/o/r/issues?direction=desc&per_page=100&sort=created&state=all']=([],200,{})
  x=score_repo(client,'o/r')
  self.assertEqual(x['dimensions']['issues']['score'],14)
  self.assertIn('不适用',x['dimensions']['issues']['evidence'])
class TestTokenHandling(unittest.TestCase):
 def test_no_token_means_unauthenticated(self):
  with tempfile.TemporaryDirectory() as d:
   c=Client(d,token='')
   self.assertFalse(c.authenticated);self.assertIsNone(c.token)
 def test_token_env_var_is_picked_up(self):
  with tempfile.TemporaryDirectory() as d:
   c=Client(d,token='placeholder-test-token')
   self.assertTrue(c.authenticated);self.assertEqual(c.token,'placeholder-test-token')
if __name__=='__main__':unittest.main()
