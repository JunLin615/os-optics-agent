# timeline: argv 1 launcher 2 root 3 data ; all threads
import sys, time, os, functools, threading, subprocess
T0=time.perf_counter(); sys.dont_write_bytecode=True
import importlib.util, pathlib
spec=importlib.util.spec_from_file_location("L",sys.argv[1]);L=importlib.util.module_from_spec(spec);spec.loader.exec_module(L)
rows=[]; rows.append(("import",0,time.perf_counter()-T0,"main"))
def wrap(owner,name):
    f=getattr(owner,name)
    @functools.wraps(f)
    def g(*a,**k):
        t=time.perf_counter()
        try: return f(*a,**k)
        finally: rows.append((name,t-T0,time.perf_counter()-t,threading.current_thread().name))
    setattr(owner,name,g)
for n in "take_turn stop_left_children recover_at_start announce_data verify_viewer start_viewer start_workbench workbench_url register_workspace_or_warn _register_once python_caches_key viewer_target ensure_tree_store viewer_supports_tree starter_file kit_parent_origin check_ipv4_loopback record_child python_caches_filled fonts_changed_at data_users choose_port running_instance process_import_request".split(): wrap(L,n)
for n in "prepare_data environment default_workspace refresh_managed _copy_missing retirable_legacy_skills user_skill_copies _remember_official_skills managed_fingerprint".split(): wrap(L.Bundle,n)
def opened(url,args): rows.append(("OPEN",time.perf_counter()-T0,0,"main")); 
L._open=lambda url,args:(opened(url,args),(_ for _ in ()).throw(KeyboardInterrupt()))
os.environ["OSO_ROOT"]=sys.argv[2]
b=L.Bundle(pathlib.Path(sys.argv[2]),pathlib.Path(sys.argv[3])); L.own_bytecode(b)
L.main(["--data-dir",sys.argv[3],"--no-browser"])
for r in sorted(rows,key=lambda r:r[1]):
    if r[2]>=0.01 or r[0]=="OPEN": print("%-32s at %6.2f took %6.3f %s"%r)
