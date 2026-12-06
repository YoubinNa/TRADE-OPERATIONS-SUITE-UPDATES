"""Reject incomplete pairs, changed installers and partial publication gates."""
import base64,copy,json,tempfile,unittest,zipfile
from unittest.mock import patch
import paired_candidate
from pathlib import Path
from candidate import check_predecessor
from paired_candidate import validate_pair,asset_hashes,activation_pair,compare_modules,decode_parts,release_assets_match
from paired_pipeline import require_gates
from verify import catalog_identity,sha,REPO
class Pair(unittest.TestCase):
 def setUp(self):
  self.s=dict(schema=1,version='0.1.35',sequence=17,requiredActiveVersion='0.1.34',releaseStage='beta',updateMode='online',publicContentReviewed=True,windowsCandidateVerified=True,candidateVerificationRuns=['https://example.invalid/verified'],notes=['Synthetic test'],assets=[dict(profile=p,path=f'packages/v0.1.35/TRADE_OPERATIONS_SUITE_{p.title()}_v0.1.35.ecuss-update.zip',releaseId='desktop-0.1.35-'+p+'-synthetic',bytes=100,sha256=str(i)*64) for i,p in enumerate(['master','user'],1)],installers=[dict(profile=p,name=f'TRADE_OPERATIONS_SUITE_{p.title()}_Setup_v0.1.35.exe',bytes=200,sha256=str(i)*64) for i,p in enumerate(['master','user'],3)])
  self.s['approval']=dict(explicit=True,scope='master-user-beta-release',approvedAt='2026-10-03T14:01:10Z',version='0.1.35',sequence=17,assetSha256=asset_hashes(self.s))
  self.c=dict(schema=1,product='ECUSS.ValidationSuite',appVersion='0.1.35',profiles=['master','user'],releaseStage='beta',installers=self.s['installers'],packages=[dict(x,repository=REPO,appVersion='0.1.35',commit='a'*40,launcherApi=4) for x in self.s['assets']])
  raw=json.dumps(dict(sequence=17,catalog=self.c)).encode();self.req=dict(state='ready',payload=base64.b64encode(raw).decode(),payloadSha256=sha(raw));self.prev=dict(sequence=16,catalog=dict(appVersion='0.1.34',profiles=['master']))
  self.e=dict(version='0.1.35',sequence=17,payloadSha256=sha(raw),packageCommit='a'*40,assetSha256=asset_hashes(self.s),profiles=['master','user'],windowsPublicDownloadChecks=21,anonymousSetupDownloads=2,helperRequestChecks=8,pairedModulesIdentical=True,publicationGateCompiledAgainstActualOldAndNew=True)
 def activate(self):return activation_pair(self.s,self.req,self.e,self.prev,{'state':'idle'})
 def test_complete(self):self.assertEqual(self.activate()['profiles'],['master','user']);catalog_identity(self.c)
 def test_update_only_requires_no_setup(self):
  self.s['distributionMode']='update-only';self.s['installers']=[]
  self.s['approval']['assetSha256']=asset_hashes(self.s)
  self.assertEqual(validate_pair(self.s)['installers'],[])
 def test_routine_update_rejects_setup(self):
  self.s['distributionMode']='update-only'
  with self.assertRaises(ValueError):validate_pair(self.s)
 def test_requested_setup_requires_explicit_request(self):
  self.s['distributionMode']='requested-setup'
  with self.assertRaises(ValueError):validate_pair(self.s)
  self.s['setupRequested']=True
  self.assertEqual(len(validate_pair(self.s)['installers']),2)
 def test_update_only_activation_keeps_all_other_gates(self):
  self.s['distributionMode']='update-only';self.s['installers']=[];self.c['installers']=[]
  self.s['approval']['assetSha256']=asset_hashes(self.s)
  raw=json.dumps(dict(sequence=17,catalog=self.c)).encode()
  self.req['payload']=base64.b64encode(raw).decode();self.req['payloadSha256']=sha(raw)
  self.e.update(payloadSha256=sha(raw),assetSha256=asset_hashes(self.s),anonymousSetupDownloads=0)
  self.assertEqual(self.activate()['profiles'],['master','user'])
  self.e['windowsPublicDownloadChecks']=0
  with self.assertRaises(ValueError):self.activate()
 def test_binary_bootstrap_transport(self):
  with tempfile.TemporaryDirectory() as folder:
   root=Path(folder);assets=[]
   for profile in ['master','user']:
    target=root/f'packages/v0.1.41/TRADE_OPERATIONS_SUITE_{profile.title()}_v0.1.41.ecuss-update.zip';target.parent.mkdir(parents=True,exist_ok=True)
    manifest=dict(appVersion='0.1.41',releaseId='desktop-0.1.41-'+profile+'-test',profile=profile,recordsBootstrap='initial-update',files=[])
    with zipfile.ZipFile(target,'w') as z:z.writestr('manifest.json',json.dumps(manifest))
    assets.append(dict(profile=profile,path=target.relative_to(root).as_posix(),bytes=target.stat().st_size,sha256=sha(target.read_bytes()),releaseId=manifest['releaseId']))
   spec=dict(version='0.1.41',distributionMode='update-only',packageTransport='git-binary',installers=[],assets=assets,recordsBootstrapApproval='YoubinNa/TRADE-OPERATIONS-WORK-RECORDS')
   with patch.object(paired_candidate,'ROOT',root):
    self.assertEqual(len(paired_candidate.restore_pair(spec)),2)
    spec.pop('recordsBootstrapApproval')
    with self.assertRaises(ValueError):paired_candidate.restore_pair(spec)
    spec['recordsBootstrapApproval']='YoubinNa/TRADE-OPERATIONS-WORK-RECORDS'
    (root/'releases/v0.1.41/transfer').mkdir(parents=True)
    with self.assertRaises(ValueError):paired_candidate.restore_pair(spec)
    (root/'releases/v0.1.41/transfer').rmdir()
    spec['packageTransport']='git-binary-parts';spec['binaryParts']={}
    for a in assets:
     target=root/a['path'];raw=target.read_bytes();part=root/f"packages/v0.1.41/transfer/{a['profile']}-000.bin";part.parent.mkdir(parents=True,exist_ok=True);part.write_bytes(raw);target.unlink()
     spec['binaryParts'][a['profile']]=[dict(path=part.relative_to(root).as_posix(),bytes=len(raw),sha256=sha(raw))]
    self.assertEqual(len(paired_candidate.restore_pair(spec)),2)
    bad=spec['binaryParts']['master'][0];(root/bad['path']).write_bytes(b'tampered')
    with self.assertRaises(ValueError):paired_candidate.restore_pair(spec)
    spec['packageTransport']='git-binary'
    (root/assets[0]['path']).write_bytes(b'altered')
    with self.assertRaises(ValueError):paired_candidate.restore_pair(spec)

 def test_large_binary_pair_and_fragment_bounds(self):
  with tempfile.TemporaryDirectory() as folder:
   root=Path(folder);assets=[];parts={}
   for profile in ['master','user']:
    target=root/f'packages/v0.1.41/TRADE_OPERATIONS_SUITE_{profile.title()}_v0.1.41.ecuss-update.zip';target.parent.mkdir(parents=True,exist_ok=True)
    manifest=dict(appVersion='0.1.41',releaseId='desktop-0.1.41-'+profile+'-test',profile=profile,recordsBootstrap='initial-update',files=[])
    with zipfile.ZipFile(target,'w') as z:z.writestr('manifest.json',json.dumps(manifest))
    raw=target.read_bytes();assets.append(dict(profile=profile,path=target.relative_to(root).as_posix(),bytes=len(raw),sha256=sha(raw),releaseId=manifest['releaseId']));target.unlink()
    parts[profile]=[]
    for i in range(28):
     chunk=raw[len(raw)*i//28:len(raw)*(i+1)//28];path=f"packages/v0.1.41/transfer/{profile}-{i:03d}.bin";p=root/path;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(chunk)
     parts[profile].append(dict(path=path,bytes=len(chunk),sha256=sha(chunk)))
   spec=dict(version='0.1.41',distributionMode='update-only',packageTransport='git-binary-parts',installers=[],assets=assets,binaryParts=parts,recordsBootstrapApproval='YoubinNa/TRADE-OPERATIONS-WORK-RECORDS')
   with patch.object(paired_candidate,'ROOT',root):
    self.assertEqual(len(paired_candidate.restore_pair(spec)),2)
    for mutation in ['too_many','empty','zero_size','wrong_total','oversize','tampered','wrong_hash']:
     bad=copy.deepcopy(spec)
     if mutation=='too_many':bad['binaryParts']['master']*=2
     elif mutation=='empty':bad['binaryParts']['master']=[]
     elif mutation=='zero_size':bad['binaryParts']['master'][0]['bytes']=0
     elif mutation=='wrong_total':bad['binaryParts']['master'][0]['bytes']+=1
     elif mutation=='oversize':bad['assets'][0]['bytes']=64*1024*1024+1
     elif mutation=='wrong_hash':bad['assets'][0]['sha256']='0'*64
     else:
      first=root/parts['master'][0]['path'];saved=first.read_bytes();first.write_bytes(b'x'*len(saved))
     with self.subTest(mutation=mutation),self.assertRaises(ValueError):paired_candidate.restore_pair(bad)
     if mutation=='tampered':first.write_bytes(saved)

 def test_recurring_records_credentials(self):
  spec=dict(version='0.1.42',recordsBootstrapApproval='YoubinNa/TRADE-OPERATIONS-WORK-RECORDS',recordsBootstrapPolicy='every-update')
  manifest=dict(recordsBootstrap='every-update',recordsCredentialGeneration=1042)
  paired_candidate.validate_records_bootstrap(spec,manifest)
  for bad in [dict(recordsBootstrap='none'),dict(recordsBootstrap='initial-update'),dict(manifest,recordsCredentialGeneration=1041),dict(manifest,recordsCredentialGeneration=1043)]:
   with self.assertRaises(ValueError):paired_candidate.validate_records_bootstrap(spec,bad)
  for bad in [dict(spec,recordsBootstrapPolicy='one-time'),dict(spec,recordsBootstrapApproval='YoubinNa/TRADE-OPERATIONS-SUITE')]:
   with self.assertRaises(ValueError):paired_candidate.validate_records_bootstrap(bad,manifest)
  paired_candidate.validate_records_bootstrap(dict(spec,version='0.1.43'),dict(manifest,recordsCredentialGeneration=1043))
  paired_candidate.validate_records_bootstrap(dict(spec,version='0.2.0'),dict(manifest,recordsCredentialGeneration=2000))
 def test_missing_user(self):
  self.s['assets'].pop()
  with self.assertRaises(ValueError):validate_pair(self.s)
 def test_duplicate_profile(self):
  self.c['packages'][1]['profile']='master'
  with self.assertRaises(ValueError):catalog_identity(self.c)
 def test_different_commit(self):
  self.c['packages'][1]['commit']='b'*40
  with self.assertRaises(ValueError):catalog_identity(self.c)
 def test_different_version(self):
  self.c['packages'][1]['appVersion']='0.1.36'
  with self.assertRaises(ValueError):catalog_identity(self.c)
 def test_changed_installer(self):
  self.s['installers'][1]['sha256']='f'*64
  with self.assertRaises(ValueError):validate_pair(self.s)
 def test_missing_installer(self):
  self.s['installers'].pop()
  with self.assertRaises(ValueError):validate_pair(self.s)
 def test_missing_review(self):
  self.s['windowsCandidateVerified']=False
  with self.assertRaises(ValueError):self.activate()
 def test_partial_preflight(self):
  for key,value in [('windowsPublicDownloadChecks',14),('anonymousSetupDownloads',1),('helperRequestChecks',7),('pairedModulesIdentical',False)]:
   old=self.e[key];self.e[key]=value
   with self.assertRaises(ValueError):self.activate()
   self.e[key]=old
 def test_future_update_cannot_drop_user(self):
  self.prev['catalog']['profiles']=['master','user'];self.s['assets'].pop()
  with self.assertRaises(ValueError):check_predecessor(self.s,self.prev)
 def test_different_modules(self):
  m=dict(appVersion='0.1.35',modules=[dict(id='psr',version='1',rulesVersion='2',capabilities=['a'])]);u=copy.deepcopy(m);u['modules'][0]['capabilities']=[];compare_modules(m,u);u['modules'][0]['rulesVersion']='3'
  with self.assertRaises(ValueError):compare_modules(m,u)
 def test_partial_postsignature_gate(self):
  s=dict(oldProfiles=['master'],windowsChecksByProfile=dict(master=36,user=15),windowsChecks=51,pairedModulesIdentical=True);require_gates(s);s['windowsChecksByProfile'].pop('user')
  with self.assertRaises(ValueError):require_gates(s)
 def test_future_both_upgrade_gates(self):
  s=dict(oldProfiles=['master','user'],windowsChecksByProfile=dict(master=36,user=36),windowsChecks=72,pairedModulesIdentical=True);require_gates(s);s['windowsChecksByProfile']['user']=15
  with self.assertRaises(ValueError):require_gates(s)
 def test_missing_release_asset(self):
  assets=[dict(name=Path(x['path']).name,size=x['bytes'],digest='sha256:'+x['sha256']) for x in self.s['assets']]+[dict(name=x['name'],size=x['bytes'],digest='sha256:'+x['sha256']) for x in self.s['installers']];r=dict(draft=False,assets=assets);release_assets_match(r,self.s);r['assets'].pop()
  with self.assertRaises(ValueError):release_assets_match(r,self.s)
 def test_resume_paced_draft_after_throttle(self):
  commit='a'*40
  tag='v'+self.s['version']
  files=[Path(x['path']) for x in self.s['assets']]
  self.s['installers']=[]
  assets=[dict(name=f.name,size=x['bytes'],digest='sha256:'+x['sha256']) for f,x in zip(files,self.s['assets'])]
  draft=dict(id=17,tag_name=tag,name='Master / User '+tag+' Beta — signing candidate',
             target_commitish=commit,body='Notes',draft=True,prerelease=True,assets=assets[:1])
  def api(path,method='GET',fields=None):
   if method=='PATCH':
    self.assertEqual(path,'/17')
    self.assertFalse(fields['draft'])
    self.assertTrue(fields['prerelease'])
    return dict(draft,draft=False)
   return [draft] if path.startswith('?') else draft
  def upload(release_id,path):
   self.assertEqual((release_id,path),(17,files[1]))
   draft['assets'].append(assets[1])
   raise paired_candidate.HTTPError('fixture',403,'throttled',{'Retry-After':'65'},None)
  with patch.object(paired_candidate,'release_api',side_effect=api), patch.object(paired_candidate,'upload_asset',side_effect=upload) as send, patch.object(paired_candidate.time,'sleep') as pause:
   paired_candidate.stage_release_assets(self.s,files,commit,'Notes')
   send.assert_called_once()
   pause.assert_any_call(65)
   draft['assets'][0]['digest']='sha256:'+'0'*64
   with self.assertRaises(ValueError):
    paired_candidate.stage_release_assets(self.s,files,commit,'Notes')
   send.assert_called_once()
 def test_transfer_tamper(self):
  with tempfile.TemporaryDirectory() as t:
   folder=Path(t);raw=b'synthetic';(folder/'user-package-000.b64').write_bytes(base64.b64encode(raw));p=dict(name='user-package-000.b64',bytes=len(raw),sha256=sha(raw));r=dict(profile='user',kind='package',parts=[p],transferBytes=len(raw),transferSha256=sha(raw));self.assertEqual(decode_parts(folder,r),raw);(folder/p['name']).write_bytes(base64.b64encode(b'changed'))
   with self.assertRaises(ValueError):decode_parts(folder,r)
if __name__=='__main__':unittest.main()


