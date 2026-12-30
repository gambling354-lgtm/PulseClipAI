import argparse, json, threading, sys
from dataclasses import asdict
from pathlib import Path
from . import core, diagnostics, demo, ranking, markers, storage, replay, review, editing, framing, trackcheck, evaluation, backup, trackroles, quality, catalog, compilation, source_tracks, projects, reelpack
from .cache import FeatureCache
def main():
    if len(sys.argv)>1 and sys.argv[1]=="--packaged-self-test":
        from .packaged import self_test
        return self_test()
    if len(sys.argv)>1 and sys.argv[1]=="--studio-worker":
        from .studio_worker import main as worker
        return worker()
    if len(sys.argv)>1 and sys.argv[1]=="--speech-worker":
        from .speech_worker import main as worker
        del sys.argv[1];return worker()
    p=argparse.ArgumentParser(description="PulseClip AI")
    p.add_argument("video",nargs="?")
    p.add_argument("--legacy",action="store_true",help="Open original advanced interface")
    p.add_argument("--count",type=int,default=20)
    p.add_argument("--min-score",type=int,default=10)
    p.add_argument("--no-crosstalk-guard",action="store_true",help="Disable duplicate game audio suppression in microphone analysis")
    p.add_argument("--separate-audio",action="store_true",help="Disable combined audio analysis")
    p.add_argument("--detect-episodes",action="store_true",help="Additional temporal game and acoustic reaction candidates")
    p.add_argument("--no-killfeed",action="store_true",help="Disable visual changes scan in the Dota 2 top-right HUD area")
    p.add_argument("--ranker",choices=["smart","legacy"],default="smart")
    p.add_argument("--audit-json",type=Path)
    p.add_argument("--trace-json",type=Path,help="Save local timeline signals and detected spans (may include recognized speech)")
    p.add_argument("--evaluate",type=Path,help="Independent source-time CSV annotation file (not analysis hints)")
    p.add_argument("--length",type=int,default=45)
    p.add_argument("--game",type=int,default=None,help="0-based audio stream; -1 disables analysis")
    p.add_argument("--mic",type=int,default=None,help="0-based microphone stream; -1 disables analysis")
    p.add_argument("--ocr",action="store_true")
    p.add_argument("--speech",action="store_true")
    p.add_argument("--speech-language",choices=["auto","ru","en"],default="auto")
    p.add_argument("--model",choices=["tiny","base","small","medium"],default="small")
    p.add_argument("--transcript-srt",type=Path)
    p.add_argument("--max-clip",type=int,default=0)
    p.add_argument("--montage-order",choices=["chronological","hook"],default="chronological")
    p.add_argument("--montage-budget",type=int,default=0)
    p.add_argument("--cpu",action="store_true")
    p.add_argument("--export",type=Path)
    p.add_argument("--crop",action="store_true")
    p.add_argument("--smart-dual",action="store_true",help="Dynamic action crop with full-screen overview")
    p.add_argument("--dual",action="store_true")
    p.add_argument("--title",default="")
    p.add_argument("--auto-title",action="store_true",help="Add a neutral evidence-based title if no explicit title")
    p.add_argument("--brand",default="",help="Optional channel text on the exported video")
    p.add_argument("--title-duration",type=int,choices=[2,3,4,5],default=3)
    p.add_argument("--caption-position",choices=["bottom","middle","top"],default="bottom")
    p.add_argument("--ocr-region",choices=["full","banner"],default="full")
    p.add_argument("--ocr-step",type=int,choices=[2,4,8],default=8)
    p.add_argument("--follow",action="store_true")
    p.add_argument("--markers",type=Path)
    p.add_argument("--embedded-markers",action="store_true",help="Use embedded chapter start timestamps as explicit hints")
    p.add_argument("--replay-json",type=Path)
    p.add_argument("--replay-offset",type=float,default=0)
    p.add_argument("--replay-player",type=int,default=0)
    p.add_argument("--gpu-decode",action="store_true")
    p.add_argument("--motion-guard",action="store_true",help="Suppress strongly supported global camera translation and uniform exposure changes (NumPy)")
    p.add_argument("--sound-folder",type=Path)
    p.add_argument("--sound-threshold",type=float,choices=[.88,.91,.94],default=.91)
    p.add_argument("--resolution",choices=["720","1080"],default="1080")
    p.add_argument("--cache",action="store_true")
    p.add_argument("--montage",type=Path)
    p.add_argument("--srt",action="store_true")
    p.add_argument("--fade",action="store_true")
    p.add_argument("--caption-style",choices=["classic","pulse","minimal"],default="pulse")
    p.add_argument("--quality",choices=["fast","balanced","high"],default="balanced")
    p.add_argument("--profile",choices=list(ranking.PROFILES),default="balanced")
    p.add_argument("--deep-ocr",action="store_true")
    p.add_argument("--classic-context",action="store_true",help="Disable speech-aware boundary refinement")
    p.add_argument("--fixed-length",action="store_true")
    p.add_argument("--subtitles",action="store_true")
    p.add_argument("--mix",action="store_true")
    p.add_argument("--audio",type=int,help="0-based export audio stream; -1 = no audio")
    p.add_argument("--audio-profile",choices=["off","speech","duck"],default="off")
    p.add_argument("--loudness",choices=["off","-18","-16","-14"],default="off",help="Measure post-mix loudness and apply bounded peak-aware gain")
    p.add_argument("--qc-loudness",action="store_true",help="Measure integrated loudness and true peak in quality check")
    p.add_argument("--game-gain",type=float,default=.75)
    p.add_argument("--mic-gain",type=float,default=1.)
    p.add_argument("--pan",nargs=2,type=float,metavar=("X","Y"),help="Fixed crop position, 0 to 1")
    p.add_argument("--fps",type=int,choices=[30,60],default=60)
    p.add_argument("--verify-render",action="store_true",help="Fully decode export before publication")
    p.add_argument("--check-exports",nargs="+",type=Path,help="Decode and inspect exported MP4 files")
    p.add_argument("--qc-json",type=Path,help="Save quality check report")
    p.add_argument("--compile-history",nargs="+",type=Path,help="Use saved clips of selected original recordings")
    p.add_argument("--compilation-output",type=Path,help="Destination for cross-recording compilation")
    p.add_argument("--resume-pack",type=Path,help="Verify completed outputs and resume a saved reel pack")
    p.add_argument("--reel-pack-output",type=Path,help="New output directory for several independent reels from --compile-history")
    p.add_argument("--reel-budget",type=int,default=60)
    p.add_argument("--max-reels",type=int,default=10)
    p.add_argument("--approved-only",action="store_true",help="Only positively rated saved clips in compilation")
    p.add_argument("--list-exports",action="store_true",help="List local export catalog as JSON")
    p.add_argument("--diagnose",action="store_true")
    p.add_argument("--benchmark-render",action="store_true",help="Measure real synthetic 1080p60 export with NVENC requested and CPU")
    p.add_argument("--backup",type=Path)
    p.add_argument("--check-backup",type=Path)
    p.add_argument("--track-check",type=float,metavar="SECONDS",help="Inspect selected game/mic tracks near this timestamp, then exit")
    p.add_argument("--save-project",type=Path,help="Save analyzed clip metadata and captions as a portable local project")
    p.add_argument("--restore-project",type=Path,help="Merge project metadata into history for the explicitly selected video")
    p.add_argument("--demo",type=Path)
    a=p.parse_args()
    if a.resume_pack:
        result=reelpack.resume(a.resume_pack,progress=lambda x,msg:print(f"{x:.0%} {msg}",file=sys.stderr),log=lambda msg:print(msg,file=sys.stderr))
        print(json.dumps(result,ensure_ascii=False,indent=2));return
    if a.restore_project:
        if not a.video:p.error("--restore-project requires original video path")
        if a.save_project:p.error("Cannot save and restore simultaneously")
        try:m,n=projects.restore(projects.read(a.restore_project),a.video)
        except (ValueError,OSError,TypeError,KeyError,core.MediaError) as exc:p.error(str(exc))
        print(json.dumps({"source":Path(m.path).name,"imported_clips":n},ensure_ascii=False));return
    if a.save_project and not a.video:p.error("--save-project requires video path")
    if a.compile_history:
        if bool(a.compilation_output)==bool(a.reel_pack_output):p.error("--compile-history requires exactly one output mode")
        items,missing=compilation.collect(a.compile_history,only_approved=a.approved_only)
        if missing:print(f"Skipped unavailable/changed sources: {len(missing)}",file=sys.stderr)
        if a.reel_pack_output:
            plan=reelpack.plan(items,a.reel_budget,a.max_reels,a.montage_order)
            layout="smart_dual" if a.smart_dual else "dual" if a.dual else "follow" if a.follow else "crop" if a.crop else "fit"
            result=reelpack.render(items,plan,a.reel_pack_output,layout,not a.cpu,mix=a.mix,auto_title=a.auto_title,
                progress=lambda x,msg:print(f"{x:.0%} {msg}",file=sys.stderr),log=lambda msg:print(msg,file=sys.stderr),
                resolution=a.resolution,fps=a.fps,quality=a.quality,subtitles=a.subtitles,srt=a.srt,fade=a.fade,
                brand=a.brand,verify_decode=a.verify_render,caption_style=a.caption_style,caption_position=a.caption_position,
                title_duration=a.title_duration,game_gain=a.game_gain,mic_gain=a.mic_gain,audio_profile=a.audio_profile,loudness_target=a.loudness)
            print(json.dumps(result,ensure_ascii=False,indent=2));return
        plan=compilation.plan(items,a.montage_budget,a.montage_order)
        chosen=[items[i] for i in plan["selected"]]
        if not chosen:p.error("No clips fit compilation budget")
        layout="smart_dual" if a.smart_dual else "dual" if a.dual else "follow" if a.follow else "crop" if a.crop else "fit"
        result=compilation.render(chosen,a.compilation_output,layout,not a.cpu,mix=a.mix,auto_title=a.auto_title,budget=a.montage_budget,
            progress=lambda x,msg:print(f"{x:.0%} {msg}",file=sys.stderr),log=lambda msg:print(msg,file=sys.stderr),
            resolution=a.resolution,fps=a.fps,quality=a.quality,subtitles=a.subtitles,srt=a.srt,fade=a.fade,
            brand=a.brand,verify_decode=a.verify_render,caption_style=a.caption_style,caption_position=a.caption_position,
            title_duration=a.title_duration,game_gain=a.game_gain,mic_gain=a.mic_gain,audio_profile=a.audio_profile,loudness_target=a.loudness)
        catalog.register(result["path"],[x.source for x in chosen],"compilation",result["encoder"],log=lambda msg:print(msg,file=sys.stderr))
        print(json.dumps(result,ensure_ascii=False,indent=2));return
    if a.compilation_output or a.reel_pack_output:p.error("Compilation output requires --compile-history")
    if a.list_exports:
        print(json.dumps(catalog.rows(),ensure_ascii=False,indent=2));return
    if a.check_exports:
        result=quality.batch(a.check_exports,measure_loudness=a.qc_loudness)
        print(quality.format_report(result))
        if a.qc_json:quality.save_report(result,a.qc_json)
        if result["summary"]["error"]:raise SystemExit(2)
        return
    if a.backup:
        print(backup.create(a.backup));return
    if a.check_backup:
        print(json.dumps(backup.verify(a.check_backup),ensure_ascii=False,indent=2));return
    if a.benchmark_render:
        print(diagnostics.render_benchmark());return
    if a.diagnose:
        print(diagnostics.inspect()); return
    if a.demo:
        print(demo.create(a.demo)); return
    if not a.video:
        if a.legacy:
            from .app import main as gui
        else:
            from .studio import main as gui
        return gui()
    m=core.probe(a.video)
    roles=source_tracks.get(m.path,len(m.audio)) or trackroles.suggest(m.audio)
    g=roles["game"] if a.game is None else None if a.game==-1 else a.game
    mic=roles["mic"] if a.mic is None else None if a.mic==-1 else a.mic
    if a.track_check is not None:
        import math
        if not math.isfinite(a.track_check):p.error("Invalid timestamp")
        print(trackcheck.format_report(trackcheck.inspect(m,a.track_check,g,mic),m,g,mic));return
    if a.count<1 or a.length<1 or a.max_clip<0 or not 0<=a.montage_budget<=3600:p.error("Invalid clip count, length or budget")
    if a.transcript_srt and not a.speech:p.error("--transcript-srt requires --speech")
    trace={};audit=[]
    if a.evaluate and a.markers and a.evaluate.resolve()==a.markers.resolve():p.error("Evaluation file must not be used as input markers")
    def report(x,s):
        import sys
        print(f"{x:.0%} {s}",file=sys.stderr)
    analysis_markers=(markers.load(a.markers,m.duration) if a.markers else [])+(replay.load(a.replay_json,m.duration,a.replay_offset,a.replay_player) if a.replay_json else [])
    clips=core.analyze(m,g,mic,a.count,a.length,a.ocr or a.deep_ocr,a.speech,model=a.model,device="cpu" if a.cpu else "cuda",progress=report,log=print,profile=a.profile,adaptive=not a.fixed_length,deep_ocr=a.deep_ocr,cache=FeatureCache(storage.ROOT/"cache",m.path) if a.cache else None,markers=analysis_markers,gpu_decode=a.gpu_decode and not a.cpu,min_score=a.min_score,sound_folder=a.sound_folder,sound_threshold=a.sound_threshold,speech_language=a.speech_language,max_clip=a.max_clip,trace=trace.update,ocr_region=a.ocr_region,ocr_step=a.ocr_step,ranker=a.ranker,detect_episodes=a.detect_episodes,fast_audio=not a.separate_audio,guard_crosstalk=not a.no_crosstalk_guard,guard_motion=a.motion_guard,smart_context=not a.classic_context,use_chapters=a.embedded_markers,detect_killfeed=not a.no_killfeed,audit=audit.extend)
    for c in clips:
        c.title=editing.clean_title(a.title) or (editing.suggested_title(c) if a.auto_title else "")
        if a.pan is not None:c.framing=framing.settings("",a.pan);c.framing_edited=True
    print(json.dumps([asdict(c) for c in clips],ensure_ascii=False,indent=2))
    if a.audit_json:
        if a.audit_json.exists():p.error("Audit destination exists")
        a.audit_json.parent.mkdir(parents=True,exist_ok=True);a.audit_json.write_text(json.dumps({"schema":1,"candidates":audit},ensure_ascii=False,indent=2),encoding="utf-8")
    if a.trace_json:
        if a.trace_json.exists():p.error("Trace destination exists")
        a.trace_json.parent.mkdir(parents=True,exist_ok=True)
        with a.trace_json.open("x",encoding="utf-8") as file:
            json.dump({"schema":1,"duration":m.duration,"signals":trace},file,ensure_ascii=False,indent=2)
    if a.evaluate:
        truth=markers.load(a.evaluate,m.duration)
        if not truth:p.error("Evaluation annotations are empty")
        print(evaluation.format_report(evaluation.evaluate(clips,truth)),file=sys.stderr)
        if a.markers or a.replay_json or a.embedded_markers:print("Warning: analysis used hints; evaluation may not be independent.",file=sys.stderr)
    if a.transcript_srt:
        if not trace.get("speech"):p.error("No speech segments available")
        if a.transcript_srt.exists():p.error("Transcript destination exists")
        a.transcript_srt.parent.mkdir(parents=True,exist_ok=True)
        editing.write_srt(a.transcript_srt,trace["speech"],0,m.duration,False)
    layout="smart_dual" if a.smart_dual else "dual" if a.dual else "follow" if a.follow else "crop" if a.crop else "fit"
    track=roles["audio"] if a.audio is None else (None if a.audio==-1 else a.audio)
    if a.save_project:
        try:projects.save(a.save_project,projects.build(m,clips,analysis_markers+trace.get("chapters",[]),{"game":g,"mic":mic,"audio":track}))
        except (ValueError,OSError,TypeError,KeyError) as exc:p.error(str(exc))
    options=dict(verify_decode=a.verify_render,brand=a.brand,audio_profile=a.audio_profile,loudness_target=a.loudness,mic_track=mic,game_gain=a.game_gain,mic_gain=a.mic_gain,subtitles=a.subtitles,mix_tracks=(g,mic) if a.mix and g is not None and mic is not None and g!=mic else None,fps=a.fps,caption_style=a.caption_style,srt=a.srt,quality=a.quality,fade=a.fade,resolution=a.resolution,caption_position=a.caption_position,title_duration=a.title_duration)
    if a.montage:
        chosen=review.montage_selection(clips,a.montage_budget,a.montage_order)
        if not chosen:p.error("No clips fit montage budget")
        result=core.export_montage(m,chosen,a.montage,layout,track,not a.cpu,progress=report,log=print,**options)
        catalog.register(result,m.path,"montage",log=lambda s:print(s,file=sys.stderr))
    if a.export:
        for i,c in enumerate(clips,1):
            target=a.export/f"{Path(m.path).stem}_clip_{i:02d}.mp4"
            encoder=core.export(m,c.start,c.end,target,layout,track,not a.cpu,progress=report,log=print,segments=c.segments,title=c.title,position=a.pan,**options)
            catalog.register(target,m.path,"clip",encoder,c,lambda s:print(s,file=sys.stderr))
if __name__=="__main__": main()
