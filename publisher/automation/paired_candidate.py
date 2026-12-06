"""One reviewed Master/User candidate, one signing payload and one activation gate."""
import base64,json,os,re,shutil,subprocess,time,urllib.request,zipfile
from datetime import datetime,timezone
from pathlib import Path
from urllib.error import HTTPError
from verify import require,sha,strict_json,signature,archive,REPO,KEY_ID,catalog_identity
ROOT=Path(__file__).resolve().parents[2]
RUNTIME_URL='https://msedge.sf.dl.delivery.mp.microsoft.com/filestreamingservice/files/06fb6ad8-1976-4e78-9ceb-3ae170edebde/MicrosoftEdgeWebView2RuntimeInstallerX64.exe'
RUNTIME_SHA='771042db15cb5c463bac51a8408e70183d7130e8ac946709384c2223da582c1b'
def write(path,value):
 path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes((json.dumps(value,ensure_ascii=False,indent=2)+'\n').encode())
def run(*args):
 result=subprocess.run([str(x) for x in args],cwd=ROOT,capture_output=True,text=True,encoding='utf-8');print(result.stdout);print(result.stderr);require(result.returncode==0,'Paired candidate command failed');return result.stdout.strip()
def sidecar_assets(s):
 assets={}
 for p in s['assets']:
  for a in p.get('fileUpdateAssets',[]):
   require(a['name'] not in assets or assets[a['name']]==a,'Conflicting shared file object')
   assets[a['name']]=a
 return assets
def asset_hashes(s):
 return {Path(x['path']).name:x['sha256'] for x in s['assets']}|{x['name']:x['sha256'] for x in s['installers']}|{n:a['sha256'] for n,a in sidecar_assets(s).items()}
def validate_file_updates(s):
 present=[p.get('fileUpdate') is not None for p in s['assets']]
 require(all(present) or not any(present),'Both profiles need file update metadata')
 if tuple(map(int,s['version'].split('.')))>=(0,1,101): require(all(present),'New releases require changed-file updates')
 for p in s['assets']:
  if p.get('fileUpdate') is None:
   require(not p.get('fileUpdateAssets'),'Unexpected file objects');continue
  f=p['fileUpdate'];require(isinstance(f,dict) and set(f)=={'schema','bytes','sha256'} and f['schema']==1 and type(f['bytes']) is int and 0<f['bytes']<=2097152 and re.fullmatch('[0-9a-f]{64}',f['sha256']),'File index reference')
  assets=p.get('fileUpdateAssets');require(isinstance(assets,list) and 4<=len(assets)<=3001,'File object inventory required')
  name=f"TRADE_OPERATIONS_SUITE_{p['profile'].title()}_v{s['version']}.files.json"
  require(len({a['name'] for a in assets})==len(assets),'Duplicate file asset')
  for a in assets:
   require(set(a)=={'name','bytes','sha256'} and re.fullmatch('[0-9a-f]{64}',a['sha256']) and type(a['bytes']) is int and 0<a['bytes']<=67108864,'File asset metadata')
   require(a['name']==name or a['name']=='ecuss-file-'+a['sha256']+'.gz','File asset name')
  require(dict(name=name,bytes=f['bytes'],sha256=f['sha256']) in assets,'Approved index asset missing')
 sidecar_assets(s)
def restore_file_updates(s):
 from file_updates import build
 folder=Path(os.environ.get('RUNNER_TEMP',str(ROOT/'_candidate-temp')))/('file-updates-'+s['version']);outputs={}
 for p in s['assets']:
  if p.get('fileUpdate') is None:continue
  reference,assets=build(ROOT/p['path'],folder)
  require(reference==p['fileUpdate'] and assets==p['fileUpdateAssets'],'File objects differ from reviewed package')
  for a in assets:outputs[a['name']]=folder/a['name']
 return list(outputs.values())
def package_catalog(s,commit):
 return [dict({k:p[k] for k in ('profile','path','releaseId','bytes','sha256')}, **({'fileUpdate':p['fileUpdate']} if p.get('fileUpdate') else {}),repository=REPO,commit=commit,appVersion=s['version'],launcherApi=4) for p in s['assets']]
def validate_pair(s):
 require(s.get('schema')==1 and re.fullmatch(r'0\.\d+\.\d+',s.get('version','')),'Paired version/schema')
 require(type(s.get('sequence')) is int and s['sequence']>0,'Paired sequence')
 require(s.get('releaseStage') in ('beta','stable') and s.get('updateMode')=='online','Paired release stage/mode')
 require(s.get('publicContentReviewed') is True and s.get('windowsCandidateVerified') is True and bool(s.get('candidateVerificationRuns')),'Paired review incomplete')
 require([x['profile'] for x in s.get('assets',[])]==['master','user'],'Both exact package profiles required')
 installers=s.setdefault('installers',[])
 require(isinstance(installers,list),'Installer list required')
 legacy=tuple(map(int,s['version'].split('.')))<=(0,1,40)
 mode=s.get('distributionMode','legacy-paired' if legacy else 'update-only')
 require(mode in ('legacy-paired','update-only','requested-setup'),'Unknown distribution mode')
 if mode=='legacy-paired':
  require(legacy and [x['profile'] for x in installers]==['master','user'],'Legacy paired installers required')
 elif mode=='update-only':
  require(not installers,'Routine updates must not include Setup')
 else:
  require(s.get('setupRequested') is True and bool(installers),'Separate Master Setup request required')
  profiles=[x['profile'] for x in installers]
  require(profiles in (['master'],['user'],['master','user']),'Invalid requested Setup profiles')
 for p in s['assets']:
  require(p['path']==f"packages/v{s['version']}/TRADE_OPERATIONS_SUITE_{p['profile'].title()}_v{s['version']}.ecuss-update.zip",'Paired package path')
  require(re.fullmatch('[0-9a-f]{64}',p['sha256']) and type(p['bytes']) is int and 0<p['bytes']<=64*1024*1024,'Paired package hash/size')
  require(p['releaseId'].startswith('desktop-'+s['version']+'-'+p['profile']+'-'),'Paired release ID')
 for p in s['installers']:
  require(p['name']==f"TRADE_OPERATIONS_SUITE_{p['profile'].title()}_Setup_v{s['version']}.exe",'Installer name')
  require(re.fullmatch('[0-9a-f]{64}',p['sha256']) and type(p['bytes']) is int and 0<p['bytes']<=400*1024*1024,'Installer hash/size')
 validate_file_updates(s)
 a=s.get('approval',{})
 require(a.get('explicit') is True and a.get('scope')=='master-user-beta-release' and bool(a.get('approvedAt')),'Explicit paired release approval required')
 require(a.get('version')==s['version'] and a.get('sequence')==s['sequence'] and a.get('assetSha256')==asset_hashes(s),'Approval belongs to other bytes')
 require(isinstance(s.get('notes'),list) and len(s['notes'])>0,'Paired user-facing notes required')
 return s
def decode_parts(folder,record):
 chunks=[];parts=record['parts'];require(0<len(parts)<=400,'Paired fragment count')
 for i,part in enumerate(parts):
  require(part['name']==f"{record['profile']}-{record['kind']}-{i:03d}.b64",'Paired fragment path/order')
  raw=base64.b64decode((folder/part['name']).read_bytes(),validate=True)
  require(len(raw)==part['bytes'] and sha(raw)==part['sha256'],'Paired fragment corruption');chunks.append(raw)
 raw=b''.join(chunks);require(len(raw)==record['transferBytes'] and sha(raw)==record['transferSha256'],'Paired compact bytes changed');return raw
def validate_records_bootstrap(s, manifest):
 version=tuple(map(int,s['version'].split('.')))
 mode=manifest.get('recordsBootstrap','none')
 if mode=='supabase':
  require(version>=(0,1,48),'Supabase bootstrap starts with the reviewed storage release')
  require(s.get('recordsBootstrapPolicy')=='supabase-public' and s.get('recordsBootstrapApproval')=='https://iiiqtzisgjvbcxwmvchf.supabase.co','Approved public Supabase project required')
  require(re.fullmatch('[0-9a-f]{64}',s.get('recordsBootstrapPublicConfigSha256','')) is not None,'Exact public configuration digest required')
  require('recordsCredentialGeneration' not in manifest,'Legacy embedded-credential generation forbidden')
  return
 if version>(0,1,41):
  require(s.get('recordsBootstrapApproval')=='YoubinNa/TRADE-OPERATIONS-WORK-RECORDS' and s.get('recordsBootstrapPolicy')=='every-update','Records-only recurring distribution policy required')
  require(len(version)==3 and all(0<=v<1000 for v in version),'Credential version range')
  generation=version[0]*1000000+version[1]*1000+version[2]
  require(mode=='every-update' and manifest.get('recordsCredentialGeneration')==generation,'Every update must carry the current versioned records connection')
 elif mode!='none':
  require(s['version']=='0.1.41' and mode=='initial-update' and s.get('recordsBootstrapApproval')=='YoubinNa/TRADE-OPERATIONS-WORK-RECORDS','Legacy records bootstrap scope')
def restore_pair(s):
 if s.get('packageTransport') in ('git-binary','git-binary-parts'):
  # Approved distribution ZIPs are Git binary blobs, never base64 source fragments.
  require(s.get('distributionMode')=='update-only' and not s['installers'],'Binary transport is update-only')
  require(not (ROOT/f"releases/v{s['version']}/transfer").exists(),'No duplicate text-encoded bootstrap archive')
  outputs=[]
  for approved in s['assets']:
   target=ROOT/approved['path']
   if s['packageTransport']=='git-binary-parts':
    chunks=[];parts=s['binaryParts'][approved['profile']]
    require(1<=len(parts)<=40,'Binary fragment count')
    require(type(approved['bytes']) is int and 0<approved['bytes']<=64*1024*1024,'Binary package size')
    require(all(type(p.get('bytes')) is int and 0<p['bytes']<=approved['bytes'] for p in parts),'Binary fragment size')
    require(sum(p['bytes'] for p in parts)==approved['bytes'],'Binary fragment total')
    for i,part in enumerate(parts):
     require(part['path']==f"packages/v{s['version']}/transfer/{approved['profile']}-{i:03d}.bin",'Binary fragment path/order')
     chunk=(ROOT/part['path']).read_bytes()
     require(len(chunk)==part['bytes'] and sha(chunk)==part['sha256'],'Binary fragment corruption');chunks.append(chunk)
    raw=b''.join(chunks)
    require(len(raw)==approved['bytes'] and sha(raw)==approved['sha256'],'Exact reviewed reconstruction failed')
    require(not target.exists() or target.read_bytes()==raw,'Immutable binary already differs')
    target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(raw)
   else:raw=target.read_bytes()
   require(len(raw)==approved['bytes'] and sha(raw)==approved['sha256'],'Exact reviewed binary changed')
   manifest=archive(target,dict(approved,appVersion=s['version']))
   validate_records_bootstrap(s, manifest)
   outputs.append(target)
  return outputs
 require(tuple(map(int,s['version'].split('.')))<=(0,1,41),'Recurring credentials require approved binary transport, never text fragments')
 require(s.get('packageTransport','base64-text')=='base64-text','Unknown package transport')
 folder=ROOT/f"releases/v{s['version']}/transfer";index=strict_json((folder/'index.json').read_bytes())
 require(index['schema']==2 and index['version']==s['version'] and index['encoding']=='base64-text','Paired transfer identity')
 records=index['assets'];require([(x['kind'],x['profile']) for x in records]==[('package','master'),('package','user')]+[('setup',x['profile']) for x in s['installers']],'Complete paired transfer required')
 cache=Path(os.environ.get('RUNNER_TEMP',str(ROOT/'_candidate-temp')))/'paired-assets';cache.mkdir(parents=True,exist_ok=True)
 runtime=None;outputs=[]
 for record in records:
  approved=next(x for x in (s['assets'] if record['kind']=='package' else s['installers']) if x['profile']==record['profile'])
  name=Path(approved['path']).name if record['kind']=='package' else approved['name']
  require(record['name']==name and record['sha256']==approved['sha256'] and record['bytes']==approved['bytes'],'Unapproved transfer asset')
  data=decode_parts(folder,record)
  if record['kind']=='setup':
   r=record['runtime'];require(r['url']==RUNTIME_URL and r['sha256']==RUNTIME_SHA and type(r['offset']) is int and 0<=r['offset']<=len(data),'Pinned runtime identity')
   if runtime is None:
    path=cache/'MicrosoftWebView2.exe'
    if not path.exists():urllib.request.urlretrieve(RUNTIME_URL,path)
    runtime=path.read_bytes();require(sha(runtime)==RUNTIME_SHA,'Microsoft runtime changed')
   require(len(runtime)==r['bytes'],'Runtime length');data=data[:r['offset']]+runtime+data[r['offset']:]
  require(len(data)==approved['bytes'] and sha(data)==approved['sha256'],'Exact reviewed reconstruction failed')
  target=ROOT/approved['path'] if record['kind']=='package' else cache/name
  require(not target.exists() or target.read_bytes()==data,'Immutable paired asset already differs');target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(data)
  if record['kind']=='package':archive(target,dict(approved,appVersion=s['version']))
  else:require(data[:2]==b'MZ','Setup PE required')
  outputs.append(target)
 return outputs
def checked_asset_names(assets, s):
    expected = {Path(x['path']).name: (x['bytes'], x['sha256']) for x in s['assets']}
    expected.update({x['name']: (x['bytes'], x['sha256']) for x in s['installers']})
    expected.update({name: (x['bytes'], x['sha256']) for name, x in sidecar_assets(s).items()})
    seen = set()
    for asset in assets:
        name = asset['name']
        require(name in expected and name not in seen, 'Unexpected or duplicate release asset')
        size, digest = expected[name]
        require(asset['size'] == size and asset['digest'] == 'sha256:' + digest, 'Paired release asset differs')
        seen.add(name)
    return seen

def release_assets_match(release, s):
    require(not release['draft'], 'Published candidate required')
    require(checked_asset_names(release['assets'], s) == set(asset_hashes(s)), 'All paired release assets required')

def release_api(path, method='GET', fields=None):
    url = 'https://api.github.com/repos/' + REPO + '/releases' + path
    data = json.dumps(fields).encode() if fields is not None else None
    request = urllib.request.Request(url, data=data, method=method, headers={'Content-Type': 'application/json'})
    request.add_unredirected_header('Authorization', 'Bearer ' + os.environ['GH_TOKEN'])
    with urllib.request.urlopen(request, timeout=90) as response:
        return strict_json(response.read())

def upload_asset(release_id, path):
    url = f'https://uploads.github.com/repos/{REPO}/releases/{release_id}/assets?name={path.name}'
    content_type = {'.gz': 'application/gzip', '.zip': 'application/zip', '.json': 'application/json'}.get(path.suffix, 'application/octet-stream')
    request = urllib.request.Request(url, data=path.read_bytes(), headers={'Content-Type': content_type})
    request.add_unredirected_header('Authorization', 'Bearer ' + os.environ['GH_TOKEN'])
    with urllib.request.urlopen(request, timeout=180) as response:
        return strict_json(response.read())

def stage_release_assets(s, outputs, commit, notes):
    tag = 'v' + s['version']
    title = 'Master / User ' + tag + ' Beta — signing candidate'
    # A draft has no published tag. Recover only the exact draft for this paired release.
    matches = [x for x in release_api('?per_page=5') if x['tag_name'] == tag]
    require(len(matches) <= 1, 'Ambiguous paired release')
    release = matches[0] if matches else release_api('', 'POST', dict(
        tag_name=tag, target_commitish=commit, name=title, body=notes, draft=True, prerelease=True))
    if not release['draft']:
        release_assets_match(release, s)
        return
    release_id = release['id']
    require(type(release_id) is int and release_id > 0, 'Invalid draft identity')
    endpoint = '/' + str(release_id)
    def checked_draft(row):
        require(row['draft'] and row['prerelease'] and row['tag_name'] == tag and row['id'] == release_id
                and row['target_commitish'] == commit and row['name'] == title
                and (row['body'] or '').strip() == notes.strip(), 'Draft differs from pinned candidate')
        return checked_asset_names(row['assets'], s)

    # Pace writes individually. A throttled request leaves the verified prefix in the draft.
    uploaded = checked_draft(release)
    for path in outputs:
        if path.name in uploaded:
            continue
        for attempt in range(3):
            time.sleep(1)
            try:
                asset = upload_asset(release_id, path)
                require(checked_asset_names([asset], s) == {path.name}, 'Uploaded asset differs')
                break
            except HTTPError as error:
                if attempt == 2 or error.code not in (403, 429):
                    raise
                delay = error.headers.get('Retry-After')
                if not delay and b'rate limit' not in error.read().lower():
                    raise
                time.sleep(max(60 * 2 ** attempt, int(delay or 0)))
                uploaded = checked_draft(release_api(endpoint))
                if path.name in uploaded:
                    break
    require(checked_draft(release_api(endpoint)) == set(asset_hashes(s)), 'Incomplete paired draft')
    published = release_api(endpoint, 'PATCH', dict(draft=False, prerelease=True, make_latest='false'))
    release_assets_match(published, s)

def stage_pair(s):
 from candidate import check_predecessor,check_slot,commit
 validate_pair(s);_,previous,_=signature((ROOT/'updates/stable-longterm.signed.json').read_bytes());check_predecessor(s,previous)
 saved=ROOT/f"publisher/requests/v{s['version']}.json";check_slot(strict_json((ROOT/'publisher/current-request.json').read_bytes()),strict_json(saved.read_bytes()) if saved.exists() else None)
 outputs=restore_pair(s)+restore_file_updates(s);folder=ROOT/f"releases/v{s['version']}";write(folder/'publish.json',s)
 (folder/'NOTES.md').write_bytes(('\n'.join(['# Master / User v'+s['version']+' '+s['releaseStage'].title(),'']+['- '+n for n in s['notes']])+'\n').encode())
 commit([x['path'] for x in s['assets']]+[folder.relative_to(ROOT).as_posix()],f"release: stage audited paired v{s['version']} Beta")
 identity=folder/'package-identity.json'
 if identity.exists():
  data=strict_json(identity.read_bytes());require(data['assetSha256']==asset_hashes(s),'Paired identity differs')
  for p in s['assets']:require(sha(subprocess.check_output(['git','show',data['commit']+':'+p['path']],cwd=ROOT))==p['sha256'],'Pinned package differs')
 else:
  data=dict(commit=run('git','rev-parse','HEAD'),assetSha256=asset_hashes(s));write(identity,data);commit([identity.relative_to(ROOT).as_posix()],f"release: pin exact paired v{s['version']} assets")
 existing=subprocess.run(['gh','api',f"repos/{REPO}/releases/tags/v{s['version']}"],cwd=ROOT,capture_output=True)
 if existing.returncode==0:release_assets_match(strict_json(existing.stdout),s)
 else:stage_release_assets(s,outputs,data['commit'],(folder/'NOTES.md').read_text(encoding='utf-8'))
def compiler():
 dotnet=shutil.which('dotnet');candidates=[]
 for line in run(dotnet,'--list-sdks').splitlines():
  m=re.match(r'([0-9.]+) \[(.+)\]',line)
  if m:
   csc=Path(m[2])/m[1]/'Roslyn/bincore/csc.dll'
   if csc.exists():candidates.append((tuple(map(int,m[1].split('.'))),csc))
 refs=Path(os.environ['ProgramFiles(x86)'])/'Reference Assemblies/Microsoft/Framework/.NETFramework/v4.8'
 return [dotnet,sorted(candidates)[-1][1],'-nologo','-target:exe','-platform:x64','-langversion:7.3','-nostdlib+','-warn:4','-warnaserror+']+['-reference:'+str(refs/(n+'.dll')) for n in ['mscorlib','System','System.Core','System.Net.Http','System.Web.Extensions','System.IO.Compression','System.Xml','System.Security']]
def compile_probe(cc,seed,folder,source):
 folder.mkdir(parents=True,exist_ok=True);shutil.copyfile(seed/'Ecuss.Desktop.exe',folder/'Ecuss.Desktop.exe');exe=folder/(Path(source).stem+'.exe');shutil.copyfile(seed/'Ecuss.Desktop.exe.config',Path(str(exe)+'.config'))
 run(*cc,'-out:'+str(exe),'-reference:'+str(folder/'Ecuss.Desktop.exe'),ROOT/'publisher/automation'/source);return exe
def compare_modules(master,user):
 clean=lambda m:[{k:v for k,v in x.items() if k!='capabilities'} for x in m['modules']]
 require(master['appVersion']==user['appVersion'] and clean(master)==clean(user),'Master/User module/rules/core versions differ')
def preflight_pair(s):
 from candidate import check_predecessor
 started=time.monotonic();require(os.name=='nt','Windows paired preflight required');work=Path(os.environ['RUNNER_TEMP'])/'paired-preflight';require(not work.exists(),'Fresh paired preflight');work.mkdir()
 _,old,_=signature((ROOT/'updates/stable-longterm.signed.json').read_bytes());check_predecessor(s,old)
 identity=strict_json((ROOT/f"releases/v{s['version']}/package-identity.json").read_bytes());packages=package_catalog(s,identity['commit'])
 manifests={}
 for p in packages:manifests[p['profile']]=archive(ROOT/p['path'],p,work/('next-'+p['profile']))
 compare_modules(manifests['master'],manifests['user'])
 for oldp in old['catalog']['packages']:archive(ROOT/oldp['path'],oldp,work/('old-'+oldp['profile']))
 source=strict_json((work/'next-master/module-sources.json').read_bytes());identity_source=lambda r:{k:r.get(k) for k in ['moduleId','repository','repositoryId','defaultBranch']}
 catalog=dict(schema=1,product='ECUSS.ValidationSuite',appVersion=s['version'],releaseStage=s['releaseStage'],profiles=['master','user'],modules=[dict(id=m['id'],repository=next(r['repository'] for r in source['modules'] if r['moduleId']==m['id']),version=m['version'],rulesVersion=m['rulesVersion']) for m in manifests['master']['modules']],packages=packages,installers=s['installers'],removedModules=s.get('removedModules',[]),repositoryRegistry=dict(schema=1,suite=identity_source(source['suite']),modules=[identity_source(r) for r in source['modules']]))
 catalog_identity(catalog);write(work/'catalog.json',catalog);cc=compiler()
 if s.get('recordsBootstrapPolicy')=='supabase-public':
  for profile in ['master','user']:
   validate_records_bootstrap(s,manifests[profile])
   probe=compile_probe(cc,work/('next-'+profile),work/('storage-'+profile),'SupabaseBootstrapProbe.cs')
   require('SUPABASE_BOOTSTRAP_OK' in run(probe,s['recordsBootstrapApproval'],s['recordsBootstrapPublicConfigSha256']),'Packaged public connection check incomplete')
 labels=['old-'+p for p in old['catalog']['profiles']]+['next-master','next-user']
 for label in labels:
  exe=compile_probe(cc,work/label,work/('probe-'+label),'CandidateDownloadProbe.cs');require('Checks: 7;' in run(exe,work/label,work/'catalog.json'),'Paired public download probe incomplete')
  compile_probe(cc,work/label,work/('gate-'+label),'UserBootstrapProbe.cs' if label=='next-user' and 'user' not in old['catalog']['profiles'] else 'PackageProbe.cs')
 file_checks=0
 if any(p.get('fileUpdate') for p in packages):
  for profile in ['master','user']:
   exe=compile_probe(cc,work/('next-'+profile),work/('file-probe-'+profile),'FileUpdateProbe.cs')
   result=run(exe,work/('old-'+profile),work/('next-'+profile),work/'catalog.json')
   require('FILE_DOWNLOAD_CHECKS=9' in result,'Anonymous file update probe incomplete');file_checks+=9
 for setup in s['installers']:
  url=f"https://github.com/{REPO}/releases/download/v{s['version']}/{setup['name']}";dest=work/setup['name'];urllib.request.urlretrieve(url,dest);require(dest.stat().st_size==setup['bytes'] and sha(dest.read_bytes())==setup['sha256'],'Anonymous exact Setup download failed')
 payload=dict(schema=1,product='ECUSS.ValidationSuite',channel='stable',sequence=s['sequence'],issuedAt=datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.0000000+00:00'),expiresAt='2099-12-31T23:59:59.0000000+00:00',catalog=catalog)
 raw=(json.dumps(payload,ensure_ascii=False,indent=2)+'\n').encode();req=dict(schema=1,product='TRADE-OPERATIONS-SUITE-PUBLISHER',channel='longterm',state='ready',minimumAssistantVersion='1.1.1',keyId=KEY_ID,payload=base64.b64encode(raw).decode(),payloadSha256=sha(raw),notes=s['notes'])
 saved=ROOT/f"publisher/requests/v{s['version']}.json"
 if saved.exists():
  req=strict_json(saved.read_bytes());raw=base64.b64decode(req['payload'],validate=True);prior=strict_json(raw);require(prior['catalog']==catalog and prior['sequence']==s['sequence'] and req['notes']==s['notes'] and req['payloadSha256']==sha(raw),'Paired retry differs')
 write(work/'request.json',req)
 with zipfile.ZipFile(ROOT/'publisher/assistant-v1.1.1/TRADE_OPERATIONS_SUITE_Master_Signing_Assistant_v1.1.1.zip') as z:z.extractall(work/'helper')
 helper=work/'helper/TRADE_OPERATIONS_SUITE_Master_Signing_Assistant_v1.1.1/Publisher.Core.psm1'
 require('HELPER_CHECKS=8' in run('powershell','-NoProfile','-File',ROOT/'publisher/automation/CheckPairedRequest.ps1',helper,work/'request.json',ROOT/'updates/stable-longterm.signed.json',work/'history',s['version'],s['sequence'],packages[0]['sha256'],packages[1]['sha256'],len(s['installers'])),'Existing helper rejects paired request')
 write(saved,req);write(ROOT/f"releases/v{s['version']}/PREFLIGHT.json",dict(schema=2,version=s['version'],sequence=s['sequence'],packageCommit=packages[0]['commit'],assetSha256=asset_hashes(s),payloadSha256=sha(raw),profiles=['master','user'],windowsPublicDownloadChecks=7*len(labels),windowsFileDownloadChecks=file_checks,anonymousSetupDownloads=len(s['installers']),helperRequestChecks=8,pairedModulesIdentical=True,publicationGateCompiledAgainstActualOldAndNew=True,productionSignaturePending=True,currentRequestActivated=False,stablePublished=False,runUrl=os.environ['RUN_URL'],preflightElapsedSeconds=round(time.monotonic()-started,3)))
def activation_pair(s,request,evidence,previous,current):
 from candidate import check_predecessor,check_slot
 validate_pair(s);check_predecessor(s,previous);check_slot(current,request);raw=base64.b64decode(request['payload'],validate=True)
 require(request['payloadSha256']==sha(raw)==evidence['payloadSha256'],'Paired checked payload differs');d=strict_json(raw);c=d['catalog'];catalog_identity(c)
 require(request['state']=='ready' and c['profiles']==['master','user'] and d['sequence']==s['sequence'] and c['appVersion']==s['version'],'Paired request identity')
 require(c.get('installers')==s['installers'] and c.get('releaseStage')==s['releaseStage'],'Paired Setup/stage identity')
 for p,a in zip(c['packages'],s['assets']):require(all(p[k]==a[k] for k in ['profile','path','releaseId','bytes','sha256']) and p['commit']==evidence['packageCommit'] and p.get('fileUpdate')==a.get('fileUpdate'),'Paired approved package differs')
 require(evidence['version']==s['version'] and evidence['sequence']==s['sequence'] and evidence['assetSha256']==asset_hashes(s),'Paired evidence identity')
 require(evidence.get('profiles')==['master','user'] and evidence.get('windowsPublicDownloadChecks')==7*(2+len(previous['catalog']['profiles'])) and evidence.get('anonymousSetupDownloads')==len(s['installers']) and evidence.get('helperRequestChecks')==8 and evidence.get('pairedModulesIdentical') is True and evidence.get('publicationGateCompiledAgainstActualOldAndNew') is True,'Paired Windows gates incomplete')
 require(evidence.get('windowsFileDownloadChecks',0)==(18 if any(p.get('fileUpdate') for p in s['assets']) else 0),'Both file download gates required')
 return dict(schema=1,enabled=True,payloadSha256=sha(raw),requiredActiveVersion=s['requiredActiveVersion'],publicContentReviewed=True,windowsCandidateVerified=True,candidateVerificationRuns=s['candidateVerificationRuns'],masterReleaseApprovedAt=s['approval']['approvedAt'],updateMode='online',scope='Master/User same version, one approved Beta release',profiles=['master','user'],releaseStage=s['releaseStage'],assetSha256=asset_hashes(s))


