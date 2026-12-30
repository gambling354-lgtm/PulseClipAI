from __future__ import annotations
import base64, json, logging, os, queue, subprocess, threading, time, traceback, hashlib
from dataclasses import replace
from logging.handlers import RotatingFileHandler
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog
from . import core, storage, diagnostics, demo, ranking, markers, replay, editing, reporting, review, reactions, framing, presets, trackcheck, evaluation, jobs, backup, __version__, trackroles, quality, theme, catalog, bookmarks, compilation, source_tracks, archive, timeline as timeline_model, clipedit, projects, reelpack, preview_cache, queuepolicy, opendota
from .cache import FeatureCache, fingerprint

BG="#100d18"; PANEL="#191423"; FIELD="#251d32"; FG="#f5f1fc"; MUTED="#b5a9c5"; PURPLE="#8850e5"; LINE="#3d304f"
CHOICES={
    "layout":{"fit":"Весь экран + фон","crop":"Центральный кроп","follow":"По движению (эксп.)","dual":"Акшен + полный экран","smart_dual":"Динамический акшен + обзор"},
    "profile":{"balanced":"Сбалансированный","action":"Экшен","reaction":"Реакции","dota":"Dota 2 • больше событий"},
    "caption_style":{"classic":"Классический","pulse":"Pulse • акцент","minimal":"Минимализм"},
    "quality":{"fast":"Быстро","balanced":"Сбалансированно","high":"Высокое"},
    "device":{"cuda":"NVIDIA CUDA","cpu":"CPU"},
    "speech_language":{"auto":"Авто","ru":"Русский","en":"Английский"},
    "ocr_region":{"full":"Весь кадр","banner":"Верхняя центральная зона"},
    "caption_position":{"bottom":"Снизу","middle":"По центру","top":"Сверху"},
    "loudness_target":{"off":"Выключено","-18":"−18 LUFS","-16":"−16 LUFS","-14":"−14 LUFS"},
    "audio_profile":{"off":"Без обработки","speech":"Чистый микрофон","duck":"Приглушать игру при речи"},
    "ranker":{"smart":"Умный отбор (без пересечений)","legacy":"Классический отбор"},
}
def fmt(s):
    s=max(0,int(s)); return f"{s//60:02d}:{s%60:02d}"
def fmt_precise(s):
    n=max(0,round(s*100));minutes,n=divmod(n,6000);seconds,cs=divmod(n,100)
    return f"{minutes:02d}:{seconds:02d}.{cs:02d}"
def parse(s):
    s=s.strip().replace(",",".")
    if ":" in s:
        a,b=s.split(":"); return int(a)*60+float(b)
    return float(s)
class App:
    def __init__(self,root):
        self.root=root; root.title(f"PulseClip AI {__version__} • Студия хайлайтов"); root.geometry("1320x840"); root.minsize(1100,740)
        root.configure(bg=BG); self.cfg=storage.settings(); storage.ROOT.mkdir(parents=True,exist_ok=True)
        self.logger=logging.getLogger("pulseclip.studio");self.logger.setLevel(logging.INFO);self.logger.propagate=False
        for handler in list(self.logger.handlers):self.logger.removeHandler(handler);handler.close()
        handler=RotatingFileHandler(storage.ROOT/"pulseclip.log",maxBytes=2_000_000,backupCount=3,encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"));self.logger.addHandler(handler)
        self.q=queue.Queue(); self._ui_query_serial={}; self.stop=None; self.media=None; self.clips=[]; self.selected=None; self.worker=None
        self._progress_lock=threading.Lock();self._progress_latest=None
        self._timeline_redraw_after=None; self._resize_after=None; self._resize_started=None; self._resize_in_progress=False; self._timeline_redraw_pending=False; self._pending_preview_at=None; self._last_ui_stall_log=0.0; self._ui_watch_expected=time.monotonic()+0.5
        self._preview_lock=threading.Lock();self._preview_request=None;self._preview_thread=None
        self.watcher=storage.Watcher(); self.batch_watcher=storage.Watcher(settle=10);self.active_batch=False; self.preview_id=0; self.image=None; self.player=None; self.source_markers=[]; self.active_job=None; self.closing=False; self.preview_file=None; self.trace={};self.undo=review.UndoStack();self.timeline_view=None;self.timeline_zoom=tk.StringVar(value="1×");self.preview_cache=preview_cache.PreviewCache();self.manual_review=False
        storage.recover_jobs()
        self.status=tk.StringVar(value="Откройте запись OBS, чтобы начать"); self.progress=tk.DoubleVar(); self.src=tk.StringVar(value="Запись не выбрана")
        self.start=tk.StringVar(value="0"); self.end=tk.StringVar(value="30"); self.seek=tk.DoubleVar(value=0)
        self.game=tk.StringVar(); self.mic=tk.StringVar(); self.audio=tk.StringVar(); self.vertical=tk.BooleanVar(value=False); self.only_favorites=tk.BooleanVar(value=False); self.pause_queue=tk.BooleanVar(value=self.cfg["queue_paused"]); self.review_filter=tk.StringVar(value="Все");self.review_order=tk.StringVar(value="Балл")
        self.vars={k:(tk.BooleanVar(value=v) if isinstance(v,bool) else tk.StringVar(value=CHOICES.get(k,{}).get(v,str(v)))) for k,v in self.cfg.items()}
        self.style(); self.build(); self.refresh_history(); self.refresh_queue(); self.root.after(100,self.poll); self.root.after(4000,self.watch); self.root.after(500,self._ui_watchdog)
        root.bind("<Configure>",self._root_configure,add="+")
        root.protocol("WM_DELETE_WINDOW",self.close)
        root.bind("<Left>",lambda e:self.keyboard_seek(e,-1));root.bind("<Right>",lambda e:self.keyboard_seek(e,1));root.bind("<Control-z>",self.undo_edit);root.bind("<Control-y>",self.redo_edit);root.bind("<Control-b>",self.split_clip)
    def style(self):
        s=ttk.Style(); s.theme_use("clam")
        s.configure(".",background=BG,foreground=FG,font=("Segoe UI",10),bordercolor=LINE,fieldbackground=FIELD,troughcolor=FIELD)
        s.configure("TFrame",background=BG); s.configure("Panel.TFrame",background=PANEL)
        s.configure("TLabel",background=BG,foreground=FG); s.configure("Panel.TLabel",background=PANEL); s.configure("Card.TFrame",background=PANEL)
        s.configure("Muted.TLabel",background=BG,foreground=MUTED); s.configure("PanelMuted.TLabel",background=PANEL,foreground=MUTED)
        s.configure("Hero.TLabel",font=("Segoe UI Semibold",24,"bold"),foreground=FG)
        s.configure("Title.TLabel",font=("Segoe UI Semibold",14,"bold"),background=PANEL)
        s.configure("TButton",background=FIELD,foreground=FG,padding=(11,7),relief="flat")
        s.map("TButton",background=[("active",LINE),("disabled",PANEL)],foreground=[("disabled",MUTED)])
        s.configure("Accent.TButton",background=PURPLE,foreground="#ffffff",font=("Segoe UI",10,"bold"))
        s.map("Accent.TButton",background=[("active","#7942dd"),("disabled",FIELD)])
        s.configure("TCheckbutton",background=PANEL,foreground=FG)
        s.map("TCheckbutton",background=[("active",PANEL)])
        s.configure("TNotebook",background=BG,borderwidth=0); s.configure("TNotebook.Tab",background=FIELD,padding=(16,10))
        s.map("TNotebook.Tab",background=[("selected",PURPLE)],foreground=[("selected","#ffffff")])
        s.configure("Treeview",background=PANEL,fieldbackground=PANEL,foreground=FG,rowheight=36,borderwidth=0)
        s.configure("Treeview.Heading",background=FIELD,foreground=MUTED,relief="flat")
        s.map("Treeview",background=[("selected","#46306c")],foreground=[("selected","#ffffff")])
        s.configure("Horizontal.TProgressbar",background=PURPLE,troughcolor=FIELD,borderwidth=0)
        s.configure("TCombobox",fieldbackground=FIELD,foreground=FG,arrowcolor=FG)
        s.map("TCombobox",fieldbackground=[("readonly",FIELD)],foreground=[("readonly",FG)])
        if os.name=="nt":
            # Native ttk drawing is more reliable under Windows DWM + mixed DPI
            # than custom PhotoImage elements during maximize/restore.
            self.theme_images=[]
            s.configure("Card.TFrame",background=PANEL,relief="flat")
            self.logger.info("Windows native ttk rendering enabled (custom image skin disabled for stability)")
        else:
            try:self.theme_images=theme.install(self.root,s,(BG,PANEL,FIELD,LINE,PURPLE))
            except tk.TclError as e:self.logger.warning("Rounded theme fallback: %s",e)
        self.root.option_add("*TCombobox*Listbox.background",FIELD); self.root.option_add("*TCombobox*Listbox.foreground",FG)
    def label(self,parent,text,style="Panel.TLabel",**kw): return ttk.Label(parent,text=text,style=style,**kw)
    def build(self):
        top=ttk.Frame(self.root,padding=(22,14)); top.pack(fill="x")
        ttk.Label(top,text="PulseClip",style="Hero.TLabel").pack(side="left")
        tk.Label(top,text=" AI",bg=BG,fg=PURPLE,font=("Segoe UI Semibold",24,"bold")).pack(side="left")
        ttk.Label(top,text="Локальная студия  •  Dota 2",style="Muted.TLabel").pack(side="left",padx=20)
        ttk.Button(top,text="Открыть запись",style="Accent.TButton",command=self.open_file).pack(side="right")
        ttk.Button(top,text="Демо",command=self.open_demo).pack(side="right",padx=8)
        ttk.Button(top,text="Проект: открыть",command=self.open_project).pack(side="right")
        ttk.Button(top,text="Сохранить проект",command=self.save_project).pack(side="right",padx=5)
        self.tabs=ttk.Notebook(self.root); self.tabs.pack(fill="both",expand=True,padx=22)
        main=ttk.Frame(self.tabs); settings=ttk.Frame(self.tabs); hist=ttk.Frame(self.tabs); queue_tab=ttk.Frame(self.tabs); exports=ttk.Frame(self.tabs)
        self.tabs.add(main,text="Студия"); self.tabs.add(settings,text="Настройки"); self.tabs.add(hist,text="История и журнал"); self.tabs.add(queue_tab,text="Очередь OBS"); self.tabs.add(exports,text="Готовые клипы")
        main.columnconfigure(0,weight=3); main.columnconfigure(1,weight=2); main.rowconfigure(0,weight=1)
        left=ttk.Frame(main,style="Card.TFrame",padding=16); left.grid(row=0,column=0,sticky="nsew",padx=(0,8),pady=8)
        right=ttk.Frame(main,style="Card.TFrame",padding=16); right.grid(row=0,column=1,sticky="nsew",padx=(0,0),pady=8)
        head=ttk.Frame(left,style="Panel.TFrame"); head.pack(fill="x")
        self.label(head,"Предпросмотр", "Title.TLabel").pack(side="left")
        ttk.Checkbutton(head,text="9:16",variable=self.vertical,command=lambda:self.request_preview(self.seek.get())).pack(side="right")
        ttk.Button(head,text="Пробный 9:16",command=self.render_preview).pack(side="right",padx=5)
        ttk.Button(head,text="Кадр",command=self.edit_framing).pack(side="right")
        ttk.Label(left,textvariable=self.src,style="PanelMuted.TLabel",wraplength=550).pack(anchor="w",pady=(4,10))
        self.video=tk.Label(left,text="Откройте видеозапись",bg="#09080e",fg=MUTED,font=("Segoe UI",12),height=12)
        self.video.pack(fill="both",expand=True)
        self.slider=ttk.Scale(left,from_=0,to=1,variable=self.seek,command=self.on_seek); self.slider.pack(fill="x",pady=(12,3))
        self.at=ttk.Label(left,text="00:00",style="PanelMuted.TLabel"); self.at.pack(anchor="w")
        self.timeline=tk.Canvas(left,height=78,bg=FIELD,highlightthickness=0)
        self.timeline.pack(fill="x",pady=(3,5)); self.timeline.bind("<Configure>",self.schedule_timeline_redraw); self.timeline.bind("<Button-1>",self.timeline_click)
        timeline_bar=ttk.Frame(left,style="Panel.TFrame");timeline_bar.pack(fill="x",pady=(0,4))
        self.timeline_scroll=ttk.Scrollbar(timeline_bar,orient="horizontal",command=self.pan_timeline);self.timeline_scroll.pack(side="left",fill="x",expand=True)
        ttk.Label(timeline_bar,text="Масштаб",style="PanelMuted.TLabel").pack(side="left",padx=(8,4))
        combo=ttk.Combobox(timeline_bar,width=6,state="readonly",textvariable=self.timeline_zoom,values=[f"{z}×" for z in timeline_model.ZOOMS]);combo.pack(side="left")
        combo.bind("<<ComboboxSelected>>",self.zoom_timeline)

        self.label(left,"Игра / микрофон / движение — фиолетовый / голубой / зелёный","PanelMuted.TLabel").pack(anchor="w")
        self.label(left,"OCR — розовый • Kill feed — золотой • Эпизоды — оранжевый • Реакции — бирюзовый / лиловый","PanelMuted.TLabel").pack(anchor="w")
        row=ttk.Frame(left,style="Panel.TFrame"); row.pack(fill="x",pady=6)
        for text,var in [("Вход",self.start),("Выход",self.end)]:
            ttk.Button(row,text=text,command=lambda v=var:v.set(f"{self.seek.get():.2f}")).pack(side="left",padx=(0,5)); ttk.Entry(row,textvariable=var,width=9).pack(side="left",padx=(0,10))
        ttk.Button(row,text="Обновить",command=self.update_bounds).pack(side="left")
        ttk.Button(row,text="Разрез",command=self.split_clip).pack(side="left",padx=5)
        row=ttk.Frame(left,style="Panel.TFrame"); row.pack(fill="x",pady=5)
        ttk.Button(row,text="▶ Просмотр",command=self.play).pack(side="left")
        ttk.Button(row,text="+ Фрагмент",command=self.manual).pack(side="left",padx=7)
        ttk.Button(row,text="Заголовок",command=self.edit_title).pack(side="left")
        ttk.Button(row,text="Экспорт MP4",style="Accent.TButton",command=self.export_one).pack(side="right")
        audio_head=ttk.Frame(left,style="Panel.TFrame");audio_head.pack(fill="x",pady=(6,0))
        self.label(audio_head,"Дорожка экспорта", "PanelMuted.TLabel").pack(side="left")
        ttk.Button(audio_head,text="Проверить звук",command=self.check_audio).pack(side="right")
        ttk.Button(audio_head,text="Авто",command=self.reset_tracks).pack(side="right",padx=5)
        self.audio_combo=ttk.Combobox(left,textvariable=self.audio,state="readonly"); self.audio_combo.pack(fill="x",pady=4);self.audio_combo.bind("<<ComboboxSelected>>",self.remember_tracks)
        self.label(right,"Найденные моменты","Title.TLabel").pack(anchor="w")
        self.label(right,"Оценка — эвристика, а не гарантия хайлайта.","PanelMuted.TLabel").pack(anchor="w",pady=(3,8))
        r=ttk.Frame(right,style="Panel.TFrame"); r.pack(fill="x")
        for text,var,name in [("Игра",self.game,"game_combo"),("Микрофон",self.mic,"mic_combo")]:
            col=ttk.Frame(r,style="Panel.TFrame"); col.pack(side="left",fill="x",expand=True,padx=(0,5))
            self.label(col,text).pack(anchor="w"); cb=ttk.Combobox(col,textvariable=var,state="readonly",width=15); cb.pack(fill="x"); setattr(self,name,cb);cb.bind("<<ComboboxSelected>>",self.remember_tracks)
        self.analyze_btn=ttk.Button(right,text="Найти моменты",style="Accent.TButton",command=self.start_analysis); self.analyze_btn.pack(fill="x",pady=10)
        filters=ttk.Frame(right,style="Panel.TFrame");filters.pack(fill="x",pady=(0,5))
        for var,values,width in [(self.review_filter,review.FILTERS,14),(self.review_order,("Балл","Время"),10)]:
            cb=ttk.Combobox(filters,textvariable=var,values=values,state="readonly",width=width);cb.pack(side="left",padx=(0,5));cb.bind("<<ComboboxSelected>>",lambda _:self.refresh_clips())
        ttk.Button(filters,text="↶",command=self.undo_edit).pack(side="right")
        ttk.Button(filters,text="↷",command=self.redo_edit).pack(side="right",padx=(0,3))
        ttk.Button(filters,text="Отбор",command=self.audit_browser).pack(side="right",padx=5)
        wrap=ttk.Frame(right,style="Panel.TFrame"); wrap.pack(fill="both",expand=True)
        self.tree=ttk.Treeview(wrap,selectmode="browse",columns=("time","score","reason"),show="headings",height=9)
        for c,title,w in [("time","Фрагмент",105),("score","Балл",48),("reason","Признаки",250)]: self.tree.heading(c,text=title); self.tree.column(c,width=w,minwidth=40,stretch=c=="reason")
        self.tree.tag_configure("odd",background="#21192d"); self.tree.tag_configure("even",background=PANEL)
        sb=ttk.Scrollbar(wrap,command=self.tree.yview); self.tree.configure(yscrollcommand=sb.set); sb.pack(side="right",fill="y"); self.tree.pack(fill="both",expand=True); self.tree.bind("<<TreeviewSelect>>",self.select)
        self.details=tk.Text(right,height=5,wrap="word",bg=FIELD,fg=FG,relief="flat",font=("Segoe UI",10),padx=8,pady=8,state="disabled"); self.details.pack(fill="x",pady=8)
        rr=ttk.Frame(right,style="Panel.TFrame"); rr.pack(fill="x")
        ttk.Button(rr,text="Удалить",command=self.remove).pack(side="left")
        ttk.Button(rr,text="★",command=self.favorite).pack(side="left",padx=5)
        ttk.Button(rr,text="👍",command=lambda:self.rate(1)).pack(side="left")
        ttk.Button(rr,text="👎",command=lambda:self.rate(-1)).pack(side="left")
        ttk.Button(rr,text="Экспорт всех",command=self.export_all).pack(side="right")
        rr2=ttk.Frame(right,style="Panel.TFrame");rr2.pack(fill="x",pady=4)
        ttk.Button(rr2,text="Метки / JSON",command=self.marker_manager).pack(side="left")
        ttk.Button(rr2,text="Match ID → убийства",command=self.import_match_id).pack(side="left",padx=5)
        ttk.Button(rr2,text="Субтитры",command=self.edit_captions).pack(side="left",padx=5)
        ttk.Button(rr2,text="Речь",command=self.speech_browser).pack(side="left")
        ttk.Button(rr2,text="Общий ролик",command=self.montage,style="Accent.TButton").pack(side="right")
        ttk.Checkbutton(right,text="Экспортировать только избранное",variable=self.only_favorites).pack(anchor="w",pady=4)
        self.build_settings(settings); self.build_history(hist); self.build_queue(queue_tab); self.build_catalog(exports)
        self.tabs.bind("<<NotebookTabChanged>>",lambda _:self.refresh_catalog() if self.tabs.select()==str(exports) else None)
        foot=ttk.Frame(self.root,padding=(22,8)); foot.pack(fill="x")
        ttk.Label(foot,textvariable=self.status,style="Muted.TLabel").pack(side="left")
        ttk.Button(foot,text="Отменить",command=self.cancel).pack(side="right")
        self.percent=ttk.Label(foot,text="0%",style="Muted.TLabel",width=5);self.percent.pack(side="right")
        ttk.Progressbar(foot,variable=self.progress,maximum=1,length=150).pack(side="right",padx=8)
    def build_settings(self,parent):
        canvas=tk.Canvas(parent,bg=PANEL,highlightthickness=0); canvas.pack(side="left",fill="both",expand=True,pady=8)
        scroll=ttk.Scrollbar(parent,orient="vertical",command=canvas.yview); scroll.pack(side="right",fill="y",pady=8); canvas.configure(yscrollcommand=scroll.set)
        frame=ttk.Frame(canvas,style="Panel.TFrame",padding=22); window=canvas.create_window(0,0,anchor="nw",window=frame)
        frame.bind("<Configure>",lambda _:canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>",lambda e:canvas.itemconfigure(window,width=e.width))
        self.root.bind_all("<MouseWheel>",lambda e:canvas.yview_scroll(-int(e.delta/120),"units") if self.tabs.index(self.tabs.select())==1 else None)
        self.label(frame,"Источники и экспорт","Title.TLabel").pack(anchor="w",pady=(0,10))
        for key,title in [("watch","Папка записей OBS"),("output","Папка готовых видео"),("sound_folder","Папка своих звуковых примеров (необязательно)")]:
            self.label(frame,title).pack(anchor="w"); row=ttk.Frame(frame,style="Panel.TFrame"); row.pack(fill="x",pady=(3,12))
            ttk.Entry(row,textvariable=self.vars[key]).pack(side="left",fill="x",expand=True)
            ttk.Button(row,text="Выбрать",command=lambda k=key:self.choose_folder(k)).pack(side="left",padx=6)
        row=ttk.Frame(frame,style="Panel.TFrame");row.pack(fill="x",pady=(0,12))
        self.label(row,"Пресет экспорта").pack(side="left")
        preset=tk.StringVar(value=next(iter(presets.PRESETS)))
        ttk.Combobox(row,textvariable=preset,values=list(presets.PRESETS),state="readonly",width=27).pack(side="left",padx=8)
        def apply_preset():
            for k,v in presets.PRESETS[preset.get()].items():self.vars[k].set(CHOICES.get(k,{}).get(v,v))
            self.status.set("Пресет выбран. Нажмите «Сохранить настройки».")
        ttk.Button(row,text="Применить",command=apply_preset).pack(side="left")
        brandrow=ttk.Frame(frame,style="Panel.TFrame");brandrow.pack(fill="x",pady=5)
        self.label(brandrow,"Имя канала на видео (необязательно, до 32 символов)").pack(side="left")
        ttk.Entry(brandrow,textvariable=self.vars["brand"],width=24).pack(side="right")
        for key,title,values in [("count","Макс. моментов",["3","5","8","12","20","30","40","60"]),("min_score","Минимальный балл (ручные метки не фильтруются)",["0","10","15","20","25","30","40","50","60"]),("length","Целевая длина клипа, сек (драка может быть длиннее)",["15","20","30","45","60"]),("max_clip","Макс. длина автоклипа (0 = без лимита)",["0","15","30","45","60","90"]),("montage_budget","Бюджет общего ролика, сек (0 = все)",["0","30","60","90","120","180"]),("layout","Кадрирование",["fit","crop","follow","dual","smart_dual"]),("ocr_region","Область OCR",["full","banner"]),("ocr_step","Интервал глубокого OCR, сек",["2","4","8"]),("caption_position","Позиция субтитров",["bottom","middle","top"]),("title_duration","Показывать заголовок, сек",["2","3","4","5"]),("device","Устройство речи",["cuda","cpu"]),("model","Модель Whisper",["tiny","base","small","medium"]),("speech_language","Язык распознавания речи",["auto","ru","en"]),("profile","Режим поиска",["dota","balanced","action","reaction"]),("ranker","Алгоритм отбора",["smart","legacy"]),("fps","Частота кадров экспорта",["30","60"]),("resolution","Вертикальное разрешение (ширина, px)",["720","1080"]),("sound_threshold","Порог сходства примеров звука",["0.88","0.91","0.94"]),("audio_profile","Обработка отдельного микрофона",["off","speech","duck"]),("loudness_target","Целевая громкость ролика (доп. аудиопроход)",["off","-18","-16","-14"]),("game_gain","Громкость игры при миксе",["0.25","0.5","0.75","1.0","1.25"]),("mic_gain","Громкость микрофона при миксе",["0.5","0.75","1.0","1.25","1.5"]),("caption_style","Стиль субтитров",["classic","pulse","minimal"]),("quality","Качество кодирования",["fast","balanced","high"]),("replay_player","Игрок в JSON матча (-1 = все; 0–9 = индекс)",["-1","0","1","2","3","4","5","6","7","8","9"])]:
            row=ttk.Frame(frame,style="Panel.TFrame"); row.pack(fill="x",pady=4)
            self.label(row,title).pack(side="left"); ttk.Combobox(row,textvariable=self.vars[key],values=[CHOICES.get(key,{}).get(v,v) for v in values],state="readonly",width=25).pack(side="right")
        row=ttk.Frame(frame,style="Panel.TFrame");row.pack(fill="x",pady=4)
        self.label(row,"JSON: секунда записи, соответствующая 00:00 матча").pack(side="left")
        ttk.Entry(row,textvariable=self.vars["replay_offset"],width=14).pack(side="right")
        for key,title in [("gpu_decode","Пробовать NVDEC / scale_cuda для анализа движения (CPU fallback)"),("guard_motion","Отличать движение камеры и общую вспышку от локального экшена (NumPy)"),("killfeed_scan","Искать kill feed Dota 2 (изменения HUD + OCR текста, если установлен Tesseract; игрок не определяется)"),("auto","Автоматически анализировать завершённые записи OBS (в т.ч. старые записи)"),("protect_review","Не переключать вручную открытую студию на следующую задачу OBS (перейдите в другую вкладку)"),("auto_export","Автоматически экспортировать найденные моменты после OBS"),("nvenc","Использовать NVIDIA NVENC, при ошибке — CPU"),("verify_decode","Полностью декодировать MP4 перед сохранением (дольше)"),("qc_loudness","Измерять LUFS и true peak при проверке готовых клипов"),("auto_title","Нейтральный заголовок по признакам клипа, если не задан вручную"),("ocr","OCR игровых надписей (нужен Tesseract eng)"),("speech","Распознавание речи (нужен faster-whisper, скачивание модели при первом запуске)"),("save_transcript","Сохранять полную расшифровку в истории (локально)"),("deep_ocr","Глубокий OCR: независимый поиск надписей по всей записи (медленнее)"),("fast_audio","Совместный анализ аудиодорожек за один проход (с резервным режимом)"),("guard_crosstalk","Не считать копию звука игры реакцией микрофона (NumPy)"),("detect_episodes","Доп. поиск игровых эпизодов и реакций микрофона без Whisper"),("use_chapters","Использовать встроенные главы записи как ручные метки"),("smart_context","Уточнять границы: сохранять событие и целые реплики"),("adaptive","Адаптивные границы: немного продлевать активные эпизоды"),("subtitles","Встроить субтитры при наличии распознанной речи"),("mix","Смешивать выбранные дорожки игры и микрофона при экспорте"),("cache","Кэшировать анализ и речь на диске (до 100 МБ)"),("learn","Учитывать мои оценки в balanced (минимум 2 👍 и 2 👎)"),("caption_words","Короткие субтитры по временным меткам слов"),("srt","Дополнительно сохранить отдельный SRT-файл"),("fade","Короткие плавные переходы в начале и конце каждого клипа"),("report","Сохранять JSON-отчёт об экспортированных роликах"),("exclude_rejected","Не экспортировать отклонённые клипы автоматически и общим роликом")]:
            ttk.Checkbutton(frame,text=title,variable=self.vars[key]).pack(anchor="w",pady=4)
        row=ttk.Frame(frame,style="Panel.TFrame"); row.pack(fill="x",pady=12)
        ttk.Button(row,text="Сохранить настройки",style="Accent.TButton",command=self.save).pack(side="left")
        ttk.Button(row,text="Диагностика ПК",command=self.diagnose).pack(side="left",padx=10)
        ttk.Button(row,text="Тест 1080p60",command=self.benchmark_render).pack(side="left")
        ttk.Button(row,text="Открыть папку клипов",command=self.open_output).pack(side="left")
        ttk.Button(row,text="Очистить кэш",command=self.clear_cache).pack(side="left",padx=8)
    def build_history(self,parent):
        frame=ttk.Frame(parent,style="Panel.TFrame",padding=14); frame.pack(fill="both",expand=True,pady=8)
        row=ttk.Frame(frame,style="Panel.TFrame");row.pack(fill="x",pady=(0,8))
        self.history_query=tk.StringVar();self.history_status=tk.StringVar(value="Все");self.history_approved=tk.BooleanVar(value=False)
        self.label(row,"Поиск записи").pack(side="left",padx=(0,8))
        query=ttk.Entry(row,textvariable=self.history_query);query.pack(side="left",fill="x",expand=True)
        query.bind("<Return>",lambda _:self.refresh_history())
        cb=ttk.Combobox(row,textvariable=self.history_status,values=("Все","На месте","Изменены","Отсутствуют","Недоступны"),state="readonly",width=17);cb.pack(side="left",padx=8)
        cb.bind("<<ComboboxSelected>>",lambda _:self.refresh_history())
        ttk.Checkbutton(row,text="Есть одобренные",variable=self.history_approved,command=self.refresh_history).pack(side="left")
        ttk.Button(row,text="Обновить",command=self.refresh_history).pack(side="left",padx=5)
        wrap=ttk.Frame(frame,style="Panel.TFrame");wrap.pack(fill="both",expand=True)
        self.hist=ttk.Treeview(wrap,columns=("file","date","n","approved","status"),show="headings",selectmode="extended")
        for c,t,w in [("file","Запись",490),("date","Обновлено",145),("n","Моменты",75),("approved","Одобрено",80),("status","Исходник",105)]:
            self.hist.heading(c,text=t);self.hist.column(c,width=w,stretch=c=="file")
        sb=ttk.Scrollbar(wrap,command=self.hist.yview);self.hist.configure(yscrollcommand=sb.set);sb.pack(side="right",fill="y");self.hist.pack(fill="both",expand=True);self.hist.bind("<Double-1>",self.open_history)
        self.hist.tag_configure("changed",foreground="#f5bf79");self.hist.tag_configure("missing",foreground="#ef9aa8")
        self.history_info=tk.StringVar();ttk.Label(frame,textvariable=self.history_info,style="PanelMuted.TLabel").pack(anchor="w",pady=(5,0))
        buttons=ttk.Frame(frame,style="Panel.TFrame");buttons.pack(fill="x",pady=12)
        ttk.Button(buttons,text="Открыть журнал ошибок",command=self.open_log).pack(side="left")
        ttk.Button(buttons,text="Резервная копия",command=self.backup_state).pack(side="left",padx=8)
        ttk.Button(buttons,text="Проверить готовые MP4",command=self.check_exports).pack(side="left")
        ttk.Button(buttons,text="Сборка из записей",style="Accent.TButton",command=self.compilation_window).pack(side="right")
        ttk.Button(buttons,text="Пакет роликов",command=self.reelpack_window).pack(side="right",padx=5)
        ttk.Button(buttons,text="Продолжить пакет",command=self.resume_pack).pack(side="right",padx=5)
        self.logs=tk.Text(frame,height=9,bg=FIELD,fg=MUTED,wrap="word",state="disabled"); self.logs.pack(fill="x")
    def resume_pack(self):
        if self.worker:return
        folder=filedialog.askdirectory(parent=self.root,title="Папка прерванного пакета",initialdir=self.cfg["output"])
        if not folder:return
        def done(result):
            self.refresh_catalog();self.status.set("Пакет готов: "+result["folder"])
        self.task(lambda stop:reelpack.resume(folder,stop,self.report,self.log),done)
    def reelpack_window(self):
        if self.worker:return
        paths=[self.hist_paths[x] for x in self.hist.selection() if x in self.hist_paths]
        if not paths:messagebox.showinfo("Пакет роликов","Выберите записи в истории с Ctrl / Shift.");return
        win=tk.Toplevel(self.root);win.title("Пакет коротких роликов");win.geometry("900x550");win.minsize(650,420);win.configure(bg=BG);win.transient(self.root);win.grab_set()
        frame=ttk.Frame(win,style="Card.TFrame",padding=14);frame.pack(fill="both",expand=True,padx=12,pady=12)
        self.label(frame,"Несколько роликов из лучших моментов","Title.TLabel").pack(anchor="w")
        self.label(frame,"Программа распределяет целые клипы без повторов и скрытого обрезания.","PanelMuted.TLabel").pack(anchor="w",pady=8)
        row=ttk.Frame(frame,style="Panel.TFrame");row.pack(fill="x")
        budget=tk.StringVar(value="60");count=tk.StringVar(value="10");approved=tk.BooleanVar(value=False);favorites=tk.BooleanVar(value=False)
        self.label(row,"До секунд").pack(side="left");ttk.Combobox(row,textvariable=budget,values=("15","30","45","60","90","120"),state="readonly",width=6).pack(side="left",padx=5)
        self.label(row,"Макс. роликов").pack(side="left");ttk.Combobox(row,textvariable=count,values=("3","5","10","20","30"),state="readonly",width=6).pack(side="left",padx=5)
        ttk.Checkbutton(row,text="Одобренные",variable=approved).pack(side="left",padx=4);ttk.Checkbutton(row,text="Избранные",variable=favorites).pack(side="left",padx=4)
        wrap=ttk.Frame(frame,style="Panel.TFrame");wrap.pack(fill="both",expand=True,pady=8)
        tree=ttk.Treeview(wrap,columns=("reel","source","bounds","score","reason"),show="headings")
        for key,label,width in [("reel","Ролик",65),("source","Исходник",250),("bounds","Таймкод",120),("score","Балл",50),("reason","Результат",180)]:
            tree.heading(key,text=label);tree.column(key,width=width,stretch=key in ("source","reason"))
        sb=ttk.Scrollbar(wrap,command=tree.yview);tree.configure(yscrollcommand=sb.set);sb.pack(side="right",fill="y");tree.pack(fill="both",expand=True)
        status=tk.StringVar();ttk.Label(frame,textvariable=status,style="PanelMuted.TLabel").pack(anchor="w")
        items=[];recipe=None;signature=None
        def replan():
            nonlocal items,recipe,signature
            try:
                items,missing=compilation.collect(paths,favorites.get(),self.cfg["exclude_rejected"],approved.get());recipe=reelpack.plan(items,int(budget.get()),int(count.get()))
                signature=(budget.get(),count.get(),approved.get(),favorites.get())
                tree.delete(*tree.get_children())
                rows=recipe["decisions"]
                for r in sorted(rows,key=lambda k:(k["reel"] is None,k["reel"] or 0,k["index"])):
                    c=items[r["index"]].clip
                    tree.insert("","end",values=(r["reel"] or "—",Path(items[r["index"]].source).name,f"{fmt(c.start)}–{fmt(c.end)}",c.score,r["reason"]))
                status.set(f"Роликов: {len(recipe['groups'])} • клипов: {sum(len(g) for g in recipe['groups'])}/{len(items)} • недоступно: {len(missing)}")
                export_btn.configure(state="normal" if recipe["groups"] else "disabled")
            except (ValueError,OSError) as exc:recipe=None;status.set(str(exc));export_btn.configure(state="disabled")
        def export():
            if signature!=(budget.get(),count.get(),approved.get(),favorites.get()):replan()
            if not recipe or not recipe["groups"]:return
            parent=filedialog.askdirectory(parent=win,title="Папка для нового пакета",initialdir=self.cfg["output"])
            if not parent:return
            import uuid
            dest=Path(parent)/("PulseClip_pack_"+time.strftime("%Y%m%d_%H%M%S")+"_"+uuid.uuid4().hex[:6])
            cfg=dict(self.cfg);frozen=list(items);plan=recipe;win.destroy()
            opts=dict(mix=cfg["mix"],auto_title=cfg["auto_title"],subtitles=cfg["subtitles"],game_gain=float(cfg["game_gain"]),mic_gain=float(cfg["mic_gain"]),fps=int(cfg["fps"]),caption_style=cfg["caption_style"],caption_words=cfg["caption_words"],srt=cfg["srt"],quality=cfg["quality"],fade=cfg["fade"],resolution=cfg["resolution"],caption_position=cfg["caption_position"],title_duration=int(cfg["title_duration"]),audio_profile=cfg["audio_profile"],loudness_target=cfg["loudness_target"],verify_decode=cfg["verify_decode"],brand=cfg["brand"])
            def done(result):
                self.refresh_catalog();self.status.set("Пакет готов: "+result["folder"])
            self.task(lambda stop:reelpack.render(frozen,plan,dest,cfg["layout"],cfg["nvenc"],stop,self.report,self.log,**opts),done)
        footer=ttk.Frame(frame,style="Panel.TFrame");footer.pack(fill="x",pady=8)
        ttk.Button(footer,text="Пересчитать",command=replan).pack(side="left")
        export_btn=ttk.Button(footer,text="Экспорт пакета",style="Accent.TButton",command=export);export_btn.pack(side="right")
        replan()
    def compilation_window(self):
        if self.worker:return
        paths=[self.hist_paths[x] for x in self.hist.selection() if x in self.hist_paths]
        if not paths:messagebox.showinfo("Сборка","Выберите записи в истории (Ctrl / Shift).");return
        win=tk.Toplevel(self.root);win.title("Сборка из нескольких записей");win.configure(bg=BG);win.geometry("970x600");win.minsize(780,480);win.transient(self.root);win.grab_set()
        frame=ttk.Frame(win,style="Card.TFrame",padding=16);frame.pack(fill="both",expand=True,padx=12,pady=12)
        self.label(frame,"Общий ролик из истории","Title.TLabel").pack(anchor="w")
        self.label(frame,"Выбирайте целые клипы. Используются сохранённые дорожки; иначе роли определяются по названиям/порядку OBS.","PanelMuted.TLabel",wraplength=900).pack(anchor="w",pady=6)
        row=ttk.Frame(frame,style="Panel.TFrame");row.pack(fill="x",pady=8)
        budget=tk.StringVar(value=self.cfg["montage_budget"] if self.cfg["montage_budget"]!="0" else "60")
        order=tk.StringVar(value="Сильный первым");approved=tk.BooleanVar(value=False);favorites=tk.BooleanVar(value=False)
        self.label(row,"Бюджет, сек").pack(side="left");budget_box=ttk.Combobox(row,textvariable=budget,values=("0","30","45","60","90","120","180"),state="readonly",width=7);budget_box.pack(side="left",padx=5)
        order_box=ttk.Combobox(row,textvariable=order,values=("Сильный первым","По записям"),state="readonly",width=17);order_box.pack(side="left",padx=5)
        ttk.Checkbutton(row,text="Только одобренные",variable=approved,command=lambda:replan()).pack(side="left",padx=4)
        ttk.Checkbutton(row,text="Только избранные",variable=favorites,command=lambda:replan()).pack(side="left",padx=4)
        info=tk.StringVar();items=[];selected=[];active_budget=0
        ttk.Button(row,text="Автоподбор",style="Accent.TButton",command=lambda:replan()).pack(side="right")
        wrap=ttk.Frame(frame,style="Panel.TFrame");wrap.pack(fill="both",expand=True)
        tree=ttk.Treeview(wrap,columns=("pos","source","bounds","score","category"),show="headings",selectmode="browse")
        for key,label,width in [("pos","Порядок",75),("source","Исходник",260),("bounds","Таймкод",120),("score","Балл",60),("category","Тип",140)]:
            tree.heading(key,text=label);tree.column(key,width=width,stretch=key in ("source","category"))
        sb=ttk.Scrollbar(wrap,command=tree.yview);tree.configure(yscrollcommand=sb.set);sb.pack(side="right",fill="y");tree.pack(fill="both",expand=True)
        tree.tag_configure("unused",foreground=MUTED)
        self.label(frame,"Вверх / вниз меняет порядок. Добавить / убрать не изменяет историю.","PanelMuted.TLabel").pack(anchor="w",pady=(8,0))
        ttk.Label(frame,textvariable=info,style="PanelMuted.TLabel",wraplength=900).pack(anchor="w",pady=8)
        footer=ttk.Frame(frame,style="Panel.TFrame");footer.pack(fill="x")
        def refresh():
            old=tree.selection();tree.delete(*tree.get_children())
            pos={i:n+1 for n,i in enumerate(selected)}
            for i in selected+[i for i in range(len(items)) if i not in pos]:
                item=items[i];c=item.clip
                tree.insert("","end",iid=str(i),tags=() if i in pos else ("unused",),values=(pos.get(i,"—"),Path(item.source).name,f"{fmt(c.start)}–{fmt(c.end)}",c.score,c.category))
            if old and tree.exists(old[0]):tree.selection_set(old[0])
            duration=sum(items[i].clip.end-items[i].clip.start for i in selected)
            info.set(f"Выбрано {len(selected)} из {len(items)} • {duration:.1f} с"+(f" / {active_budget} с" if active_budget else ""))
            render.configure(state="normal" if selected else "disabled")
        def replan():
            nonlocal items,selected,active_budget
            try:
                new,missing=compilation.collect(paths,favorites.get(),self.cfg["exclude_rejected"],approved.get())
                b=int(budget.get());result=compilation.plan(new,b,"hook" if order.get()=="Сильный первым" else "chronological")
                items=new;selected=result["selected"];active_budget=b;refresh()
                if missing:info.set(info.get()+f" • недоступно/изменено записей: {len(missing)}")
            except Exception as e:
                items=[];selected=[];refresh();messagebox.showerror("Сборка",str(e),parent=win)
        def chosen():
            sel=tree.selection();return int(sel[0]) if sel else None
        def move(delta):
            i=chosen()
            if i not in selected:return
            j=selected.index(i);k=j+delta
            if 0<=k<len(selected):selected[j],selected[k]=selected[k],selected[j];refresh()
        def toggle():
            i=chosen()
            if i is None:return
            if i in selected:selected.remove(i)
            else:
                try:compilation.validate([items[j] for j in selected+[i]],active_budget)
                except ValueError as e:messagebox.showinfo("Сборка",str(e),parent=win);return
                selected.append(i)
            refresh()
        def export():
            if self.worker or not selected:return
            # Replan is explicit; export the currently visible plan, not un-applied controls.
            if int(budget.get())!=active_budget:
                messagebox.showinfo("Сборка","Нажмите «Автоподбор», чтобы применить новый бюджет.",parent=win);return
            chosen_items=[items[i] for i in selected];cfg=self.cfg.copy();win.destroy()
            stamp=time.strftime("%Y%m%d_%H%M%S")+f"_{time.time_ns()%1000000:06d}"
            dst=Path(cfg["output"])/f"PulseClip_{stamp}_compilation.mp4"
            opts=dict(subtitles=cfg["subtitles"],game_gain=float(cfg["game_gain"]),mic_gain=float(cfg["mic_gain"]),fps=int(cfg["fps"]),caption_style=cfg["caption_style"],caption_words=cfg["caption_words"],srt=cfg["srt"],quality=cfg["quality"],fade=cfg["fade"],resolution=cfg["resolution"],caption_position=cfg["caption_position"],title_duration=int(cfg["title_duration"]),audio_profile=cfg["audio_profile"],loudness_target=cfg["loudness_target"],verify_decode=cfg["verify_decode"],brand=cfg["brand"])
            def work(stop):
                result=compilation.render(chosen_items,dst,cfg["layout"],cfg["nvenc"],stop,self.report,self.log,mix=cfg["mix"],auto_title=cfg["auto_title"],budget=active_budget,**opts)
                catalog.register(result["path"],[x.source for x in chosen_items],"compilation",result["encoder"],log=self.log)
                if cfg["report"]:
                    try:compilation.write_manifest(result,dst.with_suffix(".json"))
                    except (OSError,ValueError) as e:self.log("Отчёт не сохранён: "+str(e))
                return result
            def done(result):
                self.refresh_catalog();self.status.set("Сборка готова: "+result["path"])
                messagebox.showinfo("Сборка",f"Готово: {result['path']}")
            self.task(work,done)
        ttk.Button(footer,text="Вверх",command=lambda:move(-1)).pack(side="left")
        ttk.Button(footer,text="Вниз",command=lambda:move(1)).pack(side="left",padx=5)
        ttk.Button(footer,text="Добавить / убрать",command=toggle).pack(side="left",padx=5)
        render=ttk.Button(footer,text="Экспортировать сборку",style="Accent.TButton",command=export);render.pack(side="right")
        budget_box.bind("<<ComboboxSelected>>",lambda _:replan());order_box.bind("<<ComboboxSelected>>",lambda _:replan())
        replan()
    def build_catalog(self,parent):
        frame=ttk.Frame(parent,style="Card.TFrame",padding=18);frame.pack(fill="both",expand=True,pady=8)
        self.label(frame,"Готовые клипы","Title.TLabel").pack(anchor="w")
        self.label(frame,"Локальный каталог экспортов • без копирования видео","PanelMuted.TLabel").pack(anchor="w",pady=(4,14))
        row=ttk.Frame(frame,style="Panel.TFrame");row.pack(fill="x",pady=(0,12))
        self.catalog_query=tk.StringVar();self.catalog_filter=tk.StringVar(value="Все")
        self.label(row,"Поиск").pack(side="left",padx=(0,8))
        query=ttk.Entry(row,textvariable=self.catalog_query,width=35);query.pack(side="left",fill="x",expand=True)
        query.bind("<Return>",lambda _:self.refresh_catalog())
        cb=ttk.Combobox(row,textvariable=self.catalog_filter,state="readonly",values=("Все","На месте","Изменены","Отсутствуют","Недоступны"),width=20);cb.pack(side="left",padx=8)
        cb.bind("<<ComboboxSelected>>",lambda _:self.refresh_catalog())
        ttk.Button(row,text="Обновить",command=self.refresh_catalog).pack(side="left")
        wrap=ttk.Frame(frame,style="Panel.TFrame");wrap.pack(fill="both",expand=True)
        self.catalog_tree=ttk.Treeview(wrap,columns=("name","source","kind","duration","format","size","status"),show="headings",selectmode="browse")
        for key,label,width in [("name","Видео",260),("source","Исходник",183),("kind","Тип",90),("duration","Длина",65),("format","Формат",130),("size","МБ",60),("status","Файл",100)]:
            self.catalog_tree.heading(key,text=label);self.catalog_tree.column(key,width=width,minwidth=45,stretch=key in ("name","source"))
        sb=ttk.Scrollbar(wrap,command=self.catalog_tree.yview);self.catalog_tree.configure(yscrollcommand=sb.set);sb.pack(side="right",fill="y");self.catalog_tree.pack(fill="both",expand=True)
        self.catalog_tree.tag_configure("changed",foreground="#f5bf79");self.catalog_tree.tag_configure("missing",foreground="#ef9aa8")
        self.catalog_tree.bind("<Double-1>",lambda _:self.catalog_open())
        self.catalog_tree.bind("<<TreeviewSelect>>",lambda _:self.catalog_detail())
        self.catalog_info=tk.StringVar(value="Выберите клип")
        ttk.Label(frame,textvariable=self.catalog_info,style="PanelMuted.TLabel",wraplength=1000).pack(anchor="w",pady=12)
        row=ttk.Frame(frame,style="Panel.TFrame");row.pack(fill="x")
        ttk.Button(row,text="Открыть MP4",style="Accent.TButton",command=self.catalog_open).pack(side="left")
        ttk.Button(row,text="Папка",command=lambda:self.catalog_open(True)).pack(side="left",padx=8)
        ttk.Button(row,text="Копировать путь",command=self.catalog_copy).pack(side="left")
        ttk.Button(row,text="Проверить видео",command=self.catalog_check).pack(side="right")
        self.catalog_paths={};self.refresh_catalog()
    def _start_ui_query(self,name,fn):
        """Run small database/filesystem refreshes off the Tk event thread."""
        serial=self._ui_query_serial.get(name,0)+1;self._ui_query_serial[name]=serial
        def run():
            started=time.perf_counter()
            try:self.q.put(("ui_query",name,serial,fn(),time.perf_counter()-started))
            except Exception as exc:self.q.put(("ui_query_error",name,serial,str(exc),time.perf_counter()-started))
        threading.Thread(target=run,name=f"PulseClipUI-{name}",daemon=True).start()
    def _root_configure(self,event):
        if event.widget is not self.root or self.closing:return
        if self._resize_started is None:self._resize_started=time.monotonic()
        self._resize_in_progress=True
        if self._resize_after is not None:
            try:self.root.after_cancel(self._resize_after)
            except tk.TclError:pass
        self._resize_after=self.root.after(260,self._finish_root_resize)
    def _finish_root_resize(self):
        self._resize_after=None;self._resize_in_progress=False
        elapsed=time.monotonic()-self._resize_started if self._resize_started is not None else 0
        self._resize_started=None
        self._timeline_redraw_pending=False
        try:self.root.update_idletasks()
        except tk.TclError:pass
        self._force_native_redraw()
        self.draw_timeline()
        if self._pending_preview_at is not None and self.media and not self.worker:
            at=self._pending_preview_at;self._pending_preview_at=None;self.request_preview(at)
        if elapsed>=0.8:
            self.log(f"Окно стабилизировалось за {elapsed:.2f} с; размер {self.root.winfo_width()}×{self.root.winfo_height()}")
    def _force_native_redraw(self):
        """Invalidate the whole native window after a long Windows resize."""
        if os.name!="nt":return False
        try:
            import ctypes
            hwnd=self.root.winfo_id()
            flags=0x0001  # INVALIDATE only; no synchronous paint or erase
            ok=ctypes.windll.user32.RedrawWindow(hwnd,None,None,flags)
            if not ok:self.log("Windows redraw request was not accepted")
            return bool(ok)
        except (AttributeError,OSError,tk.TclError) as exc:
            self.log("Windows redraw fallback: "+str(exc));return False
    def _ui_watchdog(self):
        if self.closing:return
        now=time.monotonic();lag=now-self._ui_watch_expected
        if lag>0.9 and now-self._last_ui_stall_log>5:
            self._last_ui_stall_log=now
            self.log(f"UI watchdog: главный цикл не отвечал {lag:.2f} с")
        self._ui_watch_expected=now+0.5
        self.root.after(500,self._ui_watchdog)
    def refresh_catalog(self):
        if not hasattr(self,"catalog_tree"):return
        query=self.catalog_query.get();status={"Все":"all","На месте":"present","Изменены":"changed","Отсутствуют":"missing","Недоступны":"unavailable"}[self.catalog_filter.get()]
        self._start_ui_query("catalog",lambda:catalog.rows(query,status))
    def _apply_catalog_rows(self,rows):
        selected=self.catalog_selected();old=selected["path"] if selected else None
        self.catalog_tree.delete(*self.catalog_tree.get_children());self.catalog_paths={}
        for i,r in enumerate(rows):
            key=str(i);self.catalog_paths[key]=r
            self.catalog_tree.insert("","end",iid=key,tags=(r["status"],),values=(Path(r["path"]).name,Path(r["source"]).name,{"clip":"Клип","queue":"Очередь","montage":"Монтаж","compilation":"Сборка"}[r["kind"]],fmt(r["duration"]),f"{r['width']}×{r['height']} / {r['fps']:.0f}",f"{r['size']/1048576:.1f}",{"present":"На месте","changed":"Изменён","missing":"Нет файла","unavailable":"Недоступен"}[r["status"]]))
            if r["path"]==old:self.catalog_tree.selection_set(key)
        self.catalog_info.set(f"Роликов: {len(rows)} • статус по размеру и времени изменения, не проверка содержимого.")
        if self.catalog_tree.selection():self.catalog_detail()
    def catalog_selected(self):
        if not hasattr(self,"catalog_tree"):return None
        selected=self.catalog_tree.selection()
        return self.catalog_paths.get(selected[0]) if selected and hasattr(self,"catalog_paths") else None
    def catalog_detail(self):
        r=self.catalog_selected()
        if not r:return
        bounds=f" • Фрагмент {fmt(r['start'])}–{fmt(r['end'])} • Балл {r['score']}" if r["start"] is not None else ""
        if r["kind"]=="compilation":bounds=" • Источники: "+", ".join(Path(x).name for x in r["sources"])
        self.catalog_info.set(f"{r['path']}\n{time.strftime('%d.%m.%Y %H:%M',time.localtime(r['created']))} • {r['encoder'] or 'Кодировщик не сохранён'}{bounds} • статус по размеру/дате")
    def catalog_open(self,folder=False):
        r=self.catalog_selected()
        if not r:return
        path=Path(r["path"]);path=path.parent if folder else path
        if not (path.is_dir() if folder else path.is_file()):
            self.refresh_catalog();messagebox.showwarning("Каталог","Файл или папка недоступны.");return
        try:
            if os.name=="nt":os.startfile(str(path))
            else:subprocess.Popen(["xdg-open",str(path)])
        except OSError as e:messagebox.showerror("Каталог",str(e))
    def catalog_copy(self):
        r=self.catalog_selected()
        if r:self.root.clipboard_clear();self.root.clipboard_append(r["path"]);self.status.set("Путь скопирован")
    def catalog_check(self):
        r=self.catalog_selected()
        if r:self.check_exports([r["path"]])
    def build_queue(self,parent):
        frame=ttk.Frame(parent,style="Panel.TFrame",padding=14);frame.pack(fill="both",expand=True,pady=8)
        self.label(frame,"Очередь записей OBS","Title.TLabel").pack(anchor="w",pady=(0,8))
        self.label(frame,"Автоматические задачи сохраняются между запусками; отменённые и неудачные можно повторить.","PanelMuted.TLabel").pack(anchor="w")
        self.queue_hint=tk.StringVar();ttk.Label(frame,textvariable=self.queue_hint,style="PanelMuted.TLabel").pack(anchor="w",pady=(4,0))
        self.job_tree=ttk.Treeview(frame,columns=("name","state","attempts","error"),show="headings",height=12)
        for key,label,width in [("name","Запись",340),("state","Статус",130),("attempts","Попытки",75),("error","Ошибка",350)]:
            self.job_tree.heading(key,text=label);self.job_tree.column(key,width=width)
        self.job_tree.pack(fill="both",expand=True,pady=10)
        row=ttk.Frame(frame,style="Panel.TFrame");row.pack(fill="x")
        ttk.Button(row,text="Добавить видео в пакет",style="Accent.TButton",command=self.add_batch).pack(side="left")
        ttk.Button(row,text="Повторить выбранную",command=self.retry_queue).pack(side="left",padx=5)
        ttk.Button(row,text="Обновить",command=self.refresh_queue).pack(side="left",padx=8)
        ttk.Button(row,text="Снять с очереди",command=self.cancel_queue).pack(side="left")
        ttk.Checkbutton(row,text="Пауза запуска новых задач",variable=self.pause_queue,command=self.save_queue_pause).pack(side="right")
    def refresh_queue(self):
        if not hasattr(self,"job_tree"):return
        def load_rows():
            return storage.manual_paths(),storage.queue_progress(),storage.queue_rows()
        self._start_ui_query("queue",load_rows)
    def _apply_queue_rows(self,result):
        manual_paths,plans,rows=result
        selected=self.job_tree.selection();old=self.queue_paths.get(selected[0]) if selected and hasattr(self,"queue_paths") else None
        self.job_tree.delete(*self.job_tree.get_children());self.queue_paths={}
        if hasattr(self,"queue_hint"):
            self.queue_hint.set("Защита ручной студии: новые задачи запускаются вне студии." if self.cfg["protect_review"] else "Очередь может переключать запись в студии.")
        labels={"pending":"Ожидание","running":"Обработка","done":"Готово","failed":"Ошибка","cancelled":"Отменено"}
        for i,(path,size,mtime,state,attempts,error,updated) in enumerate(rows):
            key=str(i);self.queue_paths[key]=path
            self.job_tree.insert("","end",iid=key,values=(("Пакет • " if path in manual_paths else "OBS • ")+Path(path).name,labels.get(state,state)+(f" • {plans[path][0]}/{plans[path][1]}" if path in plans else ""),attempts,error))
            if path==old:self.job_tree.selection_set(key)
    def save_queue_pause(self):
        self.cfg["queue_paused"]=self.pause_queue.get();self.vars["queue_paused"].set(self.pause_queue.get());storage.save_settings(self.cfg)
    def add_batch(self):
        paths=filedialog.askopenfilenames(filetypes=[("Видео","*.mkv *.mp4 *.mov *.webm *.avi"),("Все файлы","*.*")])
        n=0
        for p in paths:
            try:
                if Path(p).suffix.lower() in core.VIDEO_EXT and storage.enqueue(p,manual=True):n+=1
            except OSError as e:self.log("Пакет: "+str(e))
        self.refresh_queue();self.status.set(f"Добавлено задач: {n} • анализ и экспорт по текущим настройкам")
    def retry_queue(self):
        sel=self.job_tree.selection()
        if sel and storage.retry_job(self.queue_paths[sel[0]]):
            self.status.set("Запись поставлена в очередь • сохранённый план будет продолжен");self.refresh_queue()
    def cancel_queue(self):
        sel=self.job_tree.selection()
        if sel and storage.cancel_pending(self.queue_paths[sel[0]]):self.refresh_queue()
    def finish_queue(self,state,error=""):
        if self.active_job:
            storage.finish_job(self.active_job,state,error);self.active_job=None;self.active_batch=False;self.refresh_queue()
    def clear_cache(self):
        if self.worker:return
        n=FeatureCache.clear(storage.ROOT/"cache");self.status.set(f"Удалено кэш-файлов: {n}")
    def save_markers(self,items):
        self.source_markers=bookmarks.save(self.media.path,self.media.duration,items,self.marker_signature)
        self.draw_timeline();self.status.set(f"Метки сохранены: {len(self.source_markers)} • учитываются при следующем анализе")
    def import_markers(self,parent=None):
        if self.worker or not self.media:return
        path=filedialog.askopenfilename(parent=parent,filetypes=[("Метки CSV / TSV или JSON матча","*.csv *.tsv *.txt *.json")])
        if not path:return
        try:
            incoming=(replay.load(path,self.media.duration,float(self.cfg["replay_offset"].replace(",",".")),int(self.cfg["replay_player"])) if Path(path).suffix.lower()==".json" else markers.load(path,self.media.duration))
            self.save_markers(self.source_markers+incoming)
        except Exception as e:messagebox.showerror("Метки",str(e),parent=parent)
    def import_match_id(self):
        if self.worker or not self.media:return
        match_id=simpledialog.askstring("Импорт матча Dota 2","Введите Match ID из истории матча Dota 2. Запрос отправится в публичный OpenDota API; ваш Steam-пароль не нужен.",parent=self.root)
        if not match_id:return
        try:
            default_slot=int(self.cfg.get("replay_player","0"));default_offset=float(str(self.cfg.get("replay_offset","0")).replace(",","."))
        except (ValueError,TypeError):default_slot=0;default_offset=0.
        slot=simpledialog.askinteger("Игрок матча","Слот игрока в матче: 0–9. Введите -1, чтобы импортировать убийства всех игроков.",initialvalue=default_slot,minvalue=-1,maxvalue=9,parent=self.root)
        if slot is None:return
        offset=simpledialog.askfloat("Синхронизация","Секунда исходного видео, соответствующая 00:00 матча. Обычно 0.",initialvalue=default_offset,minvalue=-86400,maxvalue=86400,parent=self.root)
        if offset is None:return
        media=self.media
        def work(stop):
            data=opendota.fetch_match(match_id,stop=stop)
            rows=replay.extract(data,media.duration,offset,slot)
            kills=[x for x in rows if x.get("source")=="replay" and str(x.get("label"," ")).startswith("Убийство:")]
            if not kills:raise ValueError("В выбранном слоте нет временных меток убийств. Проверьте слот игрока 0–9 в настройках; -1 импортирует события всех игроков.")
            return rows,kills,data
        def done(result):
            rows,kills,data=result
            self.save_markers(self.source_markers+rows)
            self.status.set(f"Импортировано убийств: {len(kills)} • слот {slot} • смещение {offset:g} с")
            messagebox.showinfo("Матч импортирован",f"Получено убийств выбранного игрока: {len(kills)}\nКомандных драк и целей: {max(0,len(rows)-len(kills))}\n\nТеперь нажмите «Найти моменты». Времена убийств будут использоваться как точные метки исходной записи.",parent=self.root)
        self.task(work,done)
    def marker_manager(self):
        if self.worker or not self.media:return
        win=tk.Toplevel(self.root);win.title("Метки записи");win.configure(bg=BG);win.geometry("790x480");win.minsize(630,400);win.transient(self.root);win.grab_set()
        frame=ttk.Frame(win,style="Card.TFrame",padding=16);frame.pack(fill="both",expand=True,padx=12,pady=12)
        self.label(frame,"Метки записи","Title.TLabel").pack(anchor="w")
        self.label(frame,"Импорт JSON матча может добавить точные kills_log по выбранному игроку (если матч разобран). Визуальный kill-feed сканер находит только возможные изменения ленты и не умеет определить, кто именно совершил убийство. CSV подходит для ручных меток. Всё сохраняется локально.","PanelMuted.TLabel",wraplength=700).pack(anchor="w",pady=8)
        row=ttk.Frame(frame,style="Panel.TFrame");row.pack(fill="x",pady=8)
        at=tk.StringVar(value=f"{self.seek.get():.2f}");title=tk.StringVar(value="")
        self.label(row,"Время").pack(side="left");ttk.Entry(row,textvariable=at,width=9).pack(side="left",padx=6)
        self.label(row,"Описание").pack(side="left");ttk.Entry(row,textvariable=title).pack(side="left",fill="x",expand=True,padx=6)
        def add():
            try:self.save_markers(self.source_markers+[{"time":markers.parse_time(at.get()),"label":title.get(),"source":"manual"}]);refresh()
            except Exception as e:messagebox.showerror("Метки",str(e),parent=win)
        ttk.Button(row,text="+ Добавить",style="Accent.TButton",command=add).pack(side="right")
        tree=ttk.Treeview(frame,columns=("time","label","source"),show="headings",selectmode="browse")
        for key,label,width in [("time","Время",95),("label","Описание",380),("source","Источник",110)]:
            tree.heading(key,text=label);tree.column(key,width=width,stretch=key=="label")
        tree.pack(fill="both",expand=True)
        def refresh():
            tree.delete(*tree.get_children())
            for i,m in enumerate(self.source_markers):tree.insert("","end",iid=str(i),values=(f"{m['time']:.2f}",m["label"],{"manual":"Ручная / CSV","replay":"JSON матча","chapter":"Глава"}[m["source"]]))
        def current():
            sel=tree.selection();return int(sel[0]) if sel else None
        def remove():
            i=current()
            if i is None:return
            try:self.save_markers([m for j,m in enumerate(self.source_markers) if j!=i]);refresh()
            except Exception as e:messagebox.showerror("Метки",str(e),parent=win)
        def jump():
            i=current()
            if i is not None:
                t=self.source_markers[i]["time"];self.seek.set(t);self.on_seek(str(t));win.destroy()
        row=ttk.Frame(frame,style="Panel.TFrame");row.pack(fill="x",pady=(12,0))
        ttk.Button(row,text="Импорт CSV / JSON",command=lambda:(self.import_markers(win),refresh())).pack(side="left")
        ttk.Button(row,text="Удалить метку",command=remove).pack(side="left",padx=8)
        ttk.Button(row,text="К моменту",command=jump).pack(side="right");tree.bind("<Double-1>",lambda _:jump())
        refresh()
    def speech_browser(self):
        if self.worker or not self.media:return
        source=self.media;segments=self.trace.get("speech",[])
        if not segments:
            messagebox.showinfo("Речь","Расшифровки нет. Включите распознавание речи в настройках, выберите дорожку микрофона и повторите анализ.");return
        win=tk.Toplevel(self.root);win.title("Речь • поиск по записи");win.configure(bg=PANEL);win.geometry("860x520");win.minsize(620,380);win.transient(self.root);win.grab_set()
        header=ttk.Frame(win,style="Panel.TFrame",padding=10);header.pack(fill="x")
        query=tk.StringVar();only=tk.BooleanVar(value=False);stats=tk.StringVar()
        ttk.Entry(header,textvariable=query).pack(side="left",fill="x",expand=True,padx=(0,8))
        ttk.Checkbutton(header,text="Только возможные реакции",variable=only).pack(side="left")
        table=ttk.Frame(win,style="Panel.TFrame",padding=(10,0));table.pack(fill="both",expand=True)
        tree=ttk.Treeview(table,columns=("time","text"),show="headings",selectmode="browse")
        tree.heading("time",text="Время");tree.column("time",width=100,stretch=False);tree.heading("text",text="Реплика");tree.column("text",width=600)
        sb=ttk.Scrollbar(table,command=tree.yview);tree.configure(yscrollcommand=sb.set);sb.pack(side="right",fill="y");tree.pack(fill="both",expand=True)
        details=tk.Text(win,height=3,wrap="word",bg=FIELD,fg=FG,state="disabled");details.pack(fill="x",padx=10,pady=4)
        def selected():
            sel=tree.selection()
            return segments[int(sel[0])] if sel else None
        def update(*_):
            tree.delete(*tree.get_children())
            hits=reactions.search(segments,query.get(),only.get())
            for i,seg in hits[:2000]:tree.insert("","end",iid=str(i),values=(fmt(seg["start"]),seg["text"]))
            stats.set(f"Найдено: {len(hits)}"+(" • показаны первые 2000" if len(hits)>2000 else ""))
        def show(*_):
            seg=selected()
            details.configure(state="normal");details.delete("1.0","end")
            if seg:details.insert("end",seg["text"])
            details.configure(state="disabled")
        def valid():return self.media is source and not self.worker
        def jump(add=False):
            seg=selected()
            if not seg or not valid():return
            at=(seg["start"]+seg["end"])/2
            if add:
                length=min(source.duration,self.cfg["length"],int(self.cfg["max_clip"]) or source.duration)
                a=max(0,min(at-length*.4,source.duration-length));b=a+length
                words=[x for x in segments if x["end"]>a and x["start"]<b]
                self.undo.push(self.clips);self.clips.append(core.Clip(round(a,2),round(b,2),0,["Добавлено вручную из речи"]," ".join(x["text"] for x in words),"Ручная метка",segments=words,anchor=at,manual=True,bounds_edited=True))
                self.review_filter.set("Все");self.selected=len(self.clips)-1;self.refresh_clips();self.persist()
            self.seek.set(at);self.on_seek(str(at));win.destroy()
        def save_srt():
            if not valid():return
            name=filedialog.asksaveasfilename(parent=win,defaultextension=".srt",filetypes=[("SRT","*.srt")],initialfile=Path(source.path).stem+"_speech.srt")
            if name:
                try:editing.write_srt(Path(name),segments,0,source.duration,False);stats.set("Расшифровка SRT сохранена")
                except Exception as e:messagebox.showerror("Речь",str(e),parent=win)
        tree.bind("<<TreeviewSelect>>",show);tree.bind("<Double-1>",lambda _:jump())
        query.trace_add("write",update);only.trace_add("write",update)
        footer=ttk.Frame(win,style="Panel.TFrame",padding=10);footer.pack(fill="x")
        ttk.Label(footer,textvariable=stats,style="PanelMuted.TLabel").pack(side="left")
        ttk.Button(footer,text="SRT всей записи",command=save_srt).pack(side="right")
        ttk.Button(footer,text="+ Клип",style="Accent.TButton",command=lambda:jump(True)).pack(side="right",padx=5)
        ttk.Button(footer,text="К моменту",command=jump).pack(side="right")
        update()
    def audit_browser(self):
        if self.worker or not self.media:return
        source=self.media;rows=self.trace.get("audit",[])
        if not rows:
            messagebox.showinfo("Отбор","Нет отчёта о кандидатах. Запустите анализ записи.",parent=self.root);return
        win=tk.Toplevel(self.root);win.title("Отбор • все кандидаты");win.geometry("900x580");win.minsize(700,420);win.configure(bg=PANEL);win.transient(self.root);win.grab_set()
        header=ttk.Frame(win,style="Panel.TFrame",padding=10);header.pack(fill="x")
        only=tk.BooleanVar(value=True);stats=tk.StringVar()
        ttk.Checkbutton(header,text="Только невыбранные",variable=only).pack(side="left")
        ttk.Label(header,textvariable=stats,style="PanelMuted.TLabel").pack(side="right")
        frame=ttk.Frame(win,style="Panel.TFrame",padding=(10,0));frame.pack(fill="both",expand=True)
        tree=ttk.Treeview(frame,columns=("time","score","category","reason"),show="headings",selectmode="browse")
        for key,label,width in [("time","Время",110),("score","Балл",60),("category","Категория",170),("reason","Причина отбора",320)]:
            tree.heading(key,text=label);tree.column(key,width=width,stretch=key=="reason")
        sb=ttk.Scrollbar(frame,command=tree.yview);tree.configure(yscrollcommand=sb.set);sb.pack(side="right",fill="y");tree.pack(fill="both",expand=True)
        detail=tk.Text(win,height=5,wrap="word",bg=FIELD,fg=FG,state="disabled");detail.pack(fill="x",padx=10,pady=6)
        def selected():
            sel=tree.selection();return rows[int(sel[0])] if sel else None
        def update(*_):
            tree.delete(*tree.get_children())
            for i,r in sorted(enumerate(rows),key=lambda p:(-p[1]["score"],p[1]["start"])):
                if only.get() and r["decision"]=="Выбран":continue
                tree.insert("","end",iid=str(i),values=(f"{fmt(r['start'])}–{fmt(r['end'])}",r["score"],r["category"],r["decision"]))
            stats.set(f"Кандидаты: {len(rows)} • выбрано: {sum(r['decision']=='Выбран' for r in rows)} • длительные OCR: {len(self.trace.get('ocr_ignored',[]))}")
        def details(*_):
            r=selected();detail.configure(state="normal");detail.delete("1.0","end")
            if r:
                d=r.get("details",{});parts=[f"{label}: {d.get(k,0):.1f}" for k,label in [("signal_points","Сигналы"),("ocr_points","OCR"),("sound_points","Звуки"),("speech_points","Речь"),("combat_points","Эпизод"),("acoustic_points","Микрофон"),("marker_points","Метки")]]
                if d.get("duplicate_game_audio_seconds"):parts.append(f"Копия игры: {d['duplicate_game_audio_seconds']} сек.")
                if d.get("speech_word_timing"):parts.append("Реакция привязана к словам")
                if d.get("speech_setup_in_clip"):parts.append(f"Контекст реплики: {fmt(d['speech_setup_start'])}–{fmt(d['speech_setup_end'])}")
                if "combat_focus_coverage" in d:
                    parts.append(f"Эпизод {fmt(d['combat_start'])}–{fmt(d['combat_end'])}; фокус {fmt(d['combat_focus_start'])}–{fmt(d['combat_focus_end'])}; покрытие {d['combat_focus_coverage']:.0%}")
                if d.get("nearby_mic_reaction"):parts.append("Рядом — реакция микрофона")
                if "context_coverage" in d:parts.append(f"Покрытие интервалов: {d['context_coverage']:.0%}; обрывы речи {d['context_cuts_before']} → {d['context_cuts_after']}")
                detail.insert("end"," • ".join(parts)+"\n"+"; ".join(r["reasons"])+"\n"+r["decision"]+". Балл — эвристика, не вероятность.")
            detail.configure(state="disabled")
        def valid():return self.media is source and not self.worker
        def jump(restore=False):
            r=selected()
            if not r or not valid():return
            at=r["anchor"] if r["anchor"] is not None else r["start"]
            if restore:
                a,b=r["start"],r["end"]
                if any(abs(c.start-a)<.05 and abs(c.end-b)<.05 for c in self.clips):
                    messagebox.showinfo("Отбор","Такой фрагмент уже в студии.",parent=win);return
                seg=[x for x in self.trace.get("speech",[]) if x["end"]>a and x["start"]<b]
                self.undo.push(self.clips);self.clips.append(core.Clip(a,b,r["score"],r["reasons"]+["Восстановлено из отчёта отбора"]," ".join(x["text"] for x in seg),r["category"],segments=seg,anchor=at,signals=r["signals"],manual=True,bounds_edited=True,score_details=r.get("details",{})))
                self.review_filter.set("Все");self.selected=len(self.clips)-1;self.refresh_clips();self.persist()
            self.seek.set(at);self.on_seek(str(at));win.destroy()
        def save():
            name=filedialog.asksaveasfilename(parent=win,defaultextension=".json",filetypes=[("JSON","*.json")],initialfile=Path(source.path).stem+"_candidates.json")
            if name:
                try:Path(name).write_text(json.dumps({"schema":1,"candidates":rows},ensure_ascii=False,indent=2),encoding="utf-8");self.status.set("Отчёт кандидатов сохранён")
                except OSError as e:messagebox.showerror("Отбор",str(e),parent=win)
        def save_signals():
            if not valid():return
            name=filedialog.asksaveasfilename(parent=win,defaultextension=".json",filetypes=[("JSON","*.json")],initialfile=Path(source.path).stem+"_signals.json")
            if not name:return
            # Deliberately omit the full speech transcript and candidate text.
            signals={k:v for k,v in self.trace.items() if k in ("game","mic","motion","events","ocr_ignored","episodes","acoustic","speech_reactions","duplicate_audio","motion_raw","motion_guard")}
            try:
                Path(name).write_text(json.dumps({"schema":1,"duration":source.duration,"signals":signals},ensure_ascii=False,indent=2),encoding="utf-8")
                self.status.set("Сигналы таймлайна сохранены без текста речи")
            except OSError as e:messagebox.showerror("Таймлайн",str(e),parent=win)
        def measure():
            if not valid():return
            name=filedialog.askopenfilename(parent=win,filetypes=[("Разметка CSV / TSV","*.csv *.tsv *.txt")])
            if not name:return
            try:
                truth=markers.load(name,source.duration)
                if not truth:raise ValueError("Разметка пуста")
                r=evaluation.evaluate(storage.eligible(self.clips),truth)
                messagebox.showinfo("Оценка текущих клипов",evaluation.format_report(r)+"\nЕсли метки использовались при анализе, это не независимая оценка.",parent=win)
            except Exception as e:messagebox.showerror("Разметка",str(e),parent=win)
        tree.bind("<<TreeviewSelect>>",details);tree.bind("<Double-1>",lambda _:jump());only.trace_add("write",update)
        footer=ttk.Frame(win,style="Panel.TFrame",padding=10);footer.pack(fill="x")
        ttk.Button(footer,text="Оценить по CSV",command=measure).pack(side="left")
        ttk.Button(footer,text="Кандидаты JSON",command=save).pack(side="left",padx=6)
        ttk.Button(footer,text="Сигналы JSON",command=save_signals).pack(side="left")
        ttk.Button(footer,text="Вернуть клип",style="Accent.TButton",command=lambda:jump(True)).pack(side="right")
        ttk.Button(footer,text="К моменту",command=jump).pack(side="right",padx=6)
        update()
    def check_exports(self,paths=None):
        if self.worker:return
        if paths is None:paths=filedialog.askopenfilenames(initialdir=self.cfg["output"],filetypes=[("MP4","*.mp4"),("Все файлы","*.*")],title="Выберите готовые ролики для проверки")
        if not paths:return
        def done(result):
            self.status.set("Проверка готовых видео завершена")
            win=tk.Toplevel(self.root);win.title("Проверка готовых роликов");win.configure(bg=BG);win.geometry("850x600");win.minsize(500,350)
            frame=ttk.Frame(win,padding=14);frame.pack(fill="both",expand=True)
            text=tk.Text(frame,bg=FIELD,fg=FG,wrap="word",relief="flat",font=("Segoe UI",11),padx=10,pady=10)
            scroll=ttk.Scrollbar(frame,command=text.yview);text.configure(yscrollcommand=scroll.set);scroll.pack(side="right",fill="y");text.pack(fill="both",expand=True)
            text.insert("end",quality.format_report(result));text.configure(state="disabled")
            def save():
                name=filedialog.asksaveasfilename(parent=win,defaultextension=".json",filetypes=[("JSON","*.json")],initialfile="PulseClip_quality.json")
                if name:
                    try:quality.save_report(result,name);self.status.set("Отчёт сохранён")
                    except (OSError,ValueError) as e:messagebox.showerror("Отчёт",str(e),parent=win)
            ttk.Button(win,text="Сохранить JSON",command=save).pack(side="bottom",pady=8)
        measure_loudness=self.cfg["qc_loudness"]
        self.task(lambda stop:quality.batch(paths,stop,self.report,measure_loudness=measure_loudness),done)
    def backup_state(self):
        if self.worker:return
        name=filedialog.asksaveasfilename(defaultextension=".zip",filetypes=[("ZIP","*.zip")],initialfile=time.strftime("PulseClipAI_backup_%Y%m%d_%H%M%S.zip"),title="Локальная копия настроек и истории (содержит пути и распознанный текст)")
        if not name:return
        def done(path):
            self.status.set("Резервная копия проверена")
            messagebox.showinfo("Резервная копия",f"Сохранено: {path}\nВ архиве есть локальные пути, оценки и распознанный текст; не публикуйте его.",parent=self.root)
        self.task(lambda stop:backup.create(name,stop,self.report),done)
    def check_audio(self):
        if self.worker or not self.media:return
        m=self.media;g=self.track(self.game);mi=self.track(self.mic);at=self.seek.get()
        def work(stop):return trackcheck.inspect(m,at,g,mi,stop,self.report)
        def done(result):
            report=trackcheck.format_report(result,m,g,mi);self.status.set("Проверка аудиодорожек завершена")
            messagebox.showinfo("Проверка выбранных дорожек OBS",report,parent=self.root)
        self.task(work,done)
    def current_clip(self):
        return self.clips[self.selected] if self.selected is not None and 0<=self.selected<len(self.clips) else None
    def edit_framing(self):
        clip=self.current_clip()
        if self.worker or not self.media or clip is None:return
        source=self.media;cfg=clip.framing if isinstance(clip.framing,dict) else {};layout,p=framing.resolve(clip,self.cfg["layout"]);at=self.seek.get()
        win=tk.Toplevel(self.root);win.title("Кадрирование фрагмента");win.geometry("690x620");win.minsize(620,560);win.configure(bg=PANEL);win.transient(self.root);win.grab_set()
        body=ttk.Frame(win,style="Panel.TFrame",padding=14);body.pack(fill="both",expand=True)
        holder=ttk.Frame(body,style="Panel.TFrame",width=270,height=480);holder.pack(side="left",fill="both",expand=True,padx=(0,14));holder.pack_propagate(False)
        preview=tk.Label(holder,bg="#09080e",fg=MUTED,text="Предпросмотр");preview.pack(fill="both",expand=True)
        settings=ttk.Frame(body,style="Panel.TFrame");settings.pack(side="right",fill="both",expand=True)
        labels={"":"По глобальным настройкам",**CHOICES["layout"]}
        value=tk.StringVar(value=labels.get(cfg.get("layout",""),labels[""]))
        manual=tk.BooleanVar(value=p is not None);x=tk.DoubleVar(value=(p or (.5,.5))[0]*100);y=tk.DoubleVar(value=(p or (.5,.5))[1]*100)
        self.label(settings,"Компоновка","Title.TLabel").pack(anchor="w",pady=(0,8))
        ttk.Combobox(settings,textvariable=value,values=list(labels.values()),state="readonly",width=24).pack(fill="x")
        ttk.Checkbutton(settings,text="Ручная позиция кропа",variable=manual).pack(anchor="w",pady=12)
        for label,var in [("Горизонталь: слева → направо",x),("Вертикаль: сверху → вниз",y)]:
            self.label(settings,label).pack(anchor="w");ttk.Scale(settings,from_=0,to=100,variable=var).pack(fill="x",pady=(3,14))
        self.label(settings,"Координаты задают смещение внутри доступной области. В режиме «Весь экран» обрезки нет; ручная позиция заменяет автопанорамирование.",wraplength=260).pack(anchor="w",pady=12)
        result=tk.StringVar(value="");self.label(settings,"Статичный кадр, автопанорама видна в видео","PanelMuted.TLabel",wraplength=260).pack(anchor="w");ttk.Label(settings,textvariable=result,style="PanelMuted.TLabel",wraplength=260).pack(anchor="w",pady=6)
        state={"serial":0,"timer":None,"stop":None,"closed":False};results=queue.Queue()
        def get():
            key=next(k for k,v in labels.items() if v==value.get())
            return framing.settings(key,(x.get()/100,y.get()/100) if manual.get() else None)
        def launch():
            if state["closed"]:return
            state["timer"]=None;cfg=get();effective=cfg["layout"] or self.cfg["layout"];pos=cfg["position"]
            serial=state["serial"];stop=threading.Event();state["stop"]=stop
            result.set("Формирую кадр…")
            def work():
                try:results.put((serial,core.preview_png(source,at,stop,effective,252,448,pos),None))
                except core.Cancelled:pass
                except Exception as e:results.put((serial,None,str(e)))
            threading.Thread(target=work,daemon=True).start()
        def changed(*_):
            state["serial"]+=1
            if state["stop"]:state["stop"].set()
            if state["timer"]:win.after_cancel(state["timer"])
            state["timer"]=win.after(220,launch)
        def poll():
            if state["closed"]:return
            while True:
                try:serial,data,err=results.get_nowait()
                except queue.Empty:break
                if serial!=state["serial"]:continue
                if err:result.set("Ошибка предпросмотра: "+err[:160]);continue
                img=tk.PhotoImage(data=base64.b64encode(data).decode("ascii"));preview.configure(image=img,text="");preview.image=img
                result.set("Предпросмотр готов")
            win.after(100,poll)
        def close():
            state["closed"]=True
            if state["stop"]:state["stop"].set()
            if state["timer"]:win.after_cancel(state["timer"])
            win.destroy()
        def commit():
            if self.worker or self.media is not source or not any(c is clip for c in self.clips):
                messagebox.showwarning("Кадр","Запись изменилась; откройте редактор снова.",parent=win);close();return
            self.undo.push(self.clips);clip.framing=get();clip.framing_edited=True
            self.vertical.set(True);self.refresh_clips();self.persist();close();self.request_preview(self.seek.get())
        def reset():
            value.set(labels[""]);manual.set(False);x.set(50);y.set(50)
        ttk.Button(settings,text="Сбросить",command=reset).pack(fill="x",pady=4)
        ttk.Button(settings,text="Применить к клипу",style="Accent.TButton",command=commit).pack(fill="x",pady=4)
        win.protocol("WM_DELETE_WINDOW",close)
        for var in (value,manual,x,y):var.trace_add("write",changed)
        changed();poll()
    def edit_title(self):
        if self.worker or not self.media or self.selected is None or self.selected>=len(self.clips):return
        c=self.clips[self.selected]
        value=simpledialog.askstring("Заголовок ролика","Текст в первые секунды (до 80 символов). Пустой — убрать.",initialvalue=c.title,parent=self.root)
        if value is not None:
            self.undo.push(self.clips);c.title=editing.clean_title(value);c.title_edited=True
            self.refresh_clips();self.persist()
    def edit_captions(self):
        if self.worker or not self.media or self.selected is None or self.selected>=len(self.clips):return
        clip=self.clips[self.selected]
        win=tk.Toplevel(self.root);win.title("Редактор субтитров");win.configure(bg=PANEL);win.geometry("720x420");win.transient(self.root);win.grab_set()
        ttk.Label(win,text="Относительно начала клипа: начало | конец | текст",style="Panel.TLabel").pack(anchor="w",padx=15,pady=(15,5))
        ttk.Label(win,text=f"Длина клипа: {clip.end-clip.start:.2f} сек. Например: 0.00 | 2.50 | Мой текст",style="PanelMuted.TLabel").pack(anchor="w",padx=15)
        entry=tk.Text(win,bg=FIELD,fg=FG,insertbackground=FG,wrap="word",font=("Segoe UI",11));entry.pack(fill="both",expand=True,padx=15,pady=10)
        entry.insert("1.0",editing.editable_captions(clip.segments,clip.start,clip.end))
        def save():
            try:
                segments=editing.parse_caption_lines(entry.get("1.0","end"),clip.start,clip.end)
                self.undo.push(self.clips);clip.segments=segments
                clip.transcript=" ".join(x["text"] for x in clip.segments);clip.captions_edited=True;self.persist();self.select();win.destroy()
            except Exception as e:messagebox.showerror("Субтитры",str(e),parent=win)
        ttk.Button(win,text="Сохранить субтитры",style="Accent.TButton",command=save).pack(anchor="e",padx=15,pady=(0,12))
    def rate(self,rating):
        if self.worker or self.selected is None or self.selected>=len(self.clips):return
        self.undo.push(self.clips);c=self.clips[self.selected];c.rating=0 if c.rating==rating else rating
        key=str(self.selected);self.persist();self.refresh_clips();self.select_visible(key)
    def log(self,msg):
        self.logger.info(msg); self.q.put(("log",msg))
    def save(self):
        v={k:x.get() for k,x in self.vars.items()}; v["count"]=int(v["count"]); v["length"]=int(v["length"])
        for k,options in CHOICES.items():v[k]=next((key for key,label in options.items() if label==v[k]),storage.DEFAULTS[k])
        try: float(v["replay_offset"].replace(",","."))
        except ValueError: messagebox.showerror("Настройки","Смещение JSON должно быть числом секунд");return False
        if v["sound_folder"] and not Path(v["sound_folder"]).is_dir():messagebox.showerror("Настройки","Папка звуковых примеров не существует");return False
        if v["watch"] and not Path(v["watch"]).is_dir(): messagebox.showerror("Настройки","Папка OBS не существует"); return False
        if not v["output"]: messagebox.showerror("Настройки","Укажите папку экспорта"); return False
        if v["watch"] and Path(v["watch"]).resolve()==Path(v["output"]).resolve(): messagebox.showerror("Настройки","Папка экспорта должна отличаться от папки OBS"); return False
        if v["watch"]!=self.cfg["watch"]: self.watcher=storage.Watcher()
        self.cfg=v; storage.save_settings(v); self.status.set("Настройки сохранены"); return True
    def benchmark_render(self):
        if self.worker:return
        def done(report):
            self.log(report);self.status.set("Тест экспорта завершён");self.tabs.select(2)
            messagebox.showinfo("Тест экспорта",report,parent=self.root)
        self.task(lambda stop:diagnostics.render_benchmark(stop,self.report),done)
    def diagnose(self):
        def done(report):
            self.log(report); self.status.set("Диагностика завершена"); self.tabs.select(2)
        self.task(lambda stop:diagnostics.inspect(stop,self.report),done)
    def open_output(self):
        try:
            path=Path(self.cfg["output"]); path.mkdir(parents=True,exist_ok=True)
            if os.name=="nt": os.startfile(str(path))
            else: subprocess.Popen(["xdg-open",str(path)])
        except Exception as e: messagebox.showerror("Папка клипов",str(e))
    def choose_folder(self,k):
        p=filedialog.askdirectory()
        if p: self.vars[k].set(p)
    def open_log(self):
        p=storage.ROOT/"pulseclip.log"
        if os.name=="nt": os.startfile(str(p))
        else: subprocess.Popen(["xdg-open",str(p)])
    def refresh_history(self):
        if not hasattr(self,"hist"):return
        query=self.history_query.get();status={"Все":"all","На месте":"present","Изменены":"changed","Отсутствуют":"missing","Недоступны":"unavailable"}[self.history_status.get()];approved=self.history_approved.get()
        self._start_ui_query("history",lambda:archive.list_rows(query,status,approved))
    def _apply_history_rows(self,rows):
        selected={self.hist_paths[x] for x in self.hist.selection() if hasattr(self,"hist_paths") and x in self.hist_paths}
        self.hist.delete(*self.hist.get_children());self.hist_paths={}
        for i,r in enumerate(rows):
            key=str(i);self.hist_paths[key]=r["path"]
            self.hist.insert("","end",iid=key,tags=(r["status"],),values=(r["path"],time.strftime("%d.%m.%Y %H:%M",time.localtime(r["updated"])),r["clips"],r["approved"],{"present":"На месте","changed":"Изменены","missing":"Отсутствуют","unavailable":"Недоступны"}[r["status"]]))
            if r["path"] in selected:self.hist.selection_add(key)
        self.history_info.set(f"Записей: {len(rows)} • моментов: {sum(r['clips'] for r in rows)} • Ctrl/Shift — выбор нескольких записей")
    def open_history(self,_):
        sel=self.hist.selection()
        if sel:
            path=self.hist_paths[sel[0]]
            if not Path(path).is_file():messagebox.showwarning("История","Исходник недоступен.");return
            self.load(path)
    def open_demo(self):
        if self.worker: return
        path=storage.ROOT/"demo"/"PulseClip_TEST.mkv"
        self.status.set("Создание искусственной тестовой записи…")
        self.task(lambda stop:demo.create(path,stop),lambda p:self.load(str(p)))
    def open_file(self):
        if self.worker: return
        p=filedialog.askopenfilename(filetypes=[("Видео","*.mkv *.mp4 *.mov *.webm *.avi"),("Все файлы","*.*")])
        if p: self.load(p)
    def save_project(self):
        if self.worker or not self.media:return
        if not self.source_unchanged():messagebox.showerror("Проект","Исходник изменился");return
        path=filedialog.asksaveasfilename(parent=self.root,title="Сохранить локальный проект (включает субтитры)",defaultextension=".pulseclip.json",filetypes=[("PulseClip проект","*.pulseclip.json")],initialfile=Path(self.media.path).stem+".pulseclip.json")
        if not path:return
        m=self.media;clips=list(self.clips);marks=list(self.source_markers)
        roles={"game":self.track(self.game),"mic":self.track(self.mic),"audio":self.track(self.audio)}
        expected=self.track_identity
        self.task(lambda stop:projects.save(path,projects.build(m,clips,marks,roles,expected,stop)),lambda p:self.status.set("Локальный проект сохранён: "+p.name))
    def open_project(self):
        if self.worker:return
        path=filedialog.askopenfilename(parent=self.root,title="Открыть проект",filetypes=[("PulseClip проект","*.pulseclip.json"),("JSON","*.json")])
        if not path:return
        try:project=projects.read(path)
        except (ValueError,OSError,TypeError,KeyError) as exc:messagebox.showerror("Проект",str(exc));return
        source=filedialog.askopenfilename(parent=self.root,title="Выберите оригинальную запись проекта",initialdir=str(Path(path).parent),initialfile=project["source"]["name"],filetypes=[("Видео","*.mkv *.mp4 *.mov *.webm *.avi"),("Все файлы","*.*")])
        if not source:return
        def done(result):
            m,n=result;self.log(f"Восстановлен проект: добавлено клипов {n}; существующие правки сохранены")
            self.load(m.path)
        self.task(lambda stop:projects.restore(project,source,stop),done)
    def task(self,fn,done):
        if self.worker: return False
        self.cancel_preview()
        self.stop=threading.Event(); self.progress.set(0);self.percent.configure(text="0%")
        def work():
            try: self.q.put(("done",done,fn(self.stop)))
            except core.Cancelled: self.q.put(("cancel",))
            except Exception as e: self.log(traceback.format_exc()); self.q.put(("error",str(e)))
        self.worker=threading.Thread(target=work,daemon=True); self.worker.start(); return True
    def report(self,p,s):
        # Progress is state, not a log: coalesce bursts so Tk never has to
        # replay thousands of stale percentage updates after a long decode.
        with self._progress_lock:self._progress_latest=(p,s)
    def cancel(self):
        if self.stop: self.stop.set(); self.status.set("Отмена…")
    def load(self,path,auto=False):
        if self.worker: return
        self.status.set("Чтение записи…")
        def done(m):
            if getattr(self,"seek_after",None): self.root.after_cancel(self.seek_after); self.seek_after=None
            self.media=m; self.manual_review=not auto; self.timeline_view=timeline_model.View(m.duration);self.timeline_zoom.set("1×");self.clips=storage.stored(m.path) or []; self.trace=storage.stored_trace(m.path);self.undo.clear();self.selected=None; self.source_markers=[]
            self.marker_signature=bookmarks.signature(m.path);self.track_identity=tuple(fingerprint(m.path))
            try:self.source_markers=bookmarks.get(m.path,m.duration)
            except (OSError,ValueError) as e:self.log("Метки: "+str(e))
            self.src.set(f"{Path(m.path).name}  •  {m.width}×{m.height}  •  {fmt(m.duration)}")
            self.slider.configure(to=m.duration); self.seek.set(0); self.start.set("0"); self.end.set(str(round(min(45,m.duration),2)))
            tracks=["Нет"]+[f"{i+1}: {t['title']}" for i,t in enumerate(m.audio)]
            for cb in (self.game_combo,self.mic_combo,self.audio_combo): cb.configure(values=tracks)
            saved_roles=source_tracks.get(m.path,len(m.audio),self.track_identity)
            roles=saved_roles or trackroles.suggest(m.audio)
            for variable,key in ((self.game,"game"),(self.mic,"mic"),(self.audio,"audio")):
                index=roles[key];variable.set(tracks[index+1] if index is not None else "Нет")
            if roles.get("inferred") and len(m.audio)>1:self.log("Дорожки OBS выбраны по предполагаемому порядку. Проверьте игру и микрофон через проверку дорожек.")
            self.refresh_clips(); self.request_preview(0); self.tabs.select(0); self.status.set("Запись открыта")
            if auto:
                plan=storage.get_plan(m.path)
                if plan:self.run_saved_plan(plan)
                else:self.start_analysis(auto=True)
        self.task(lambda stop:core.probe(path,stop),done)
    def reset_tracks(self):
        if self.worker or not self.media:return
        try:
            source_tracks.reset(self.media,self.track_identity)
            roles=trackroles.suggest(self.media.audio)
            for var,key in ((self.game,"game"),(self.mic,"mic"),(self.audio,"audio")):
                t=roles[key];var.set(f"{t+1}: {self.media.audio[t]['title']}" if t is not None else "Нет")
            self.status.set("Выбраны автоматические роли дорожек; проверьте звук")
        except Exception as e:self.log("Автовыбор дорожек: "+str(e))
    def remember_tracks(self,_=None):
        if not self.media:return
        try:
            source_tracks.save(self.media,{"game":self.track(self.game),"mic":self.track(self.mic),"audio":self.track(self.audio)},self.track_identity)
            self.status.set("Выбор аудиодорожек сохранён для этой записи")
        except Exception as e:self.log("Дорожки не сохранены: "+str(e))
    def track(self,var):
        s=var.get(); return int(s.split(":")[0])-1 if s and s!="Нет" else None
    def source_unchanged(self):
        try:return bookmarks.signature(self.media.path)==self.marker_signature
        except (OSError,AttributeError):return False
    def start_analysis(self,auto=False):
        if self.worker or not self.media: return
        if not self.source_unchanged():
            self.status.set("Запись изменилась. Откройте её заново.")
            if auto:self.finish_queue("failed","Исходник изменился после открытия")
            return
        m=self.media; g=self.track(self.game); mic=self.track(self.mic); cfg=self.cfg.copy();export_track=self.track(self.audio)
        old=list(self.clips); source_markers=list(self.source_markers)
        preferences=ranking.learned_weights(storage.feedback()) if cfg["learn"] else None
        def done(result):
            clips,trace=result
            self.undo.push(old);self.trace=trace;storage.remember_trace(m.path,{k:v for k,v in trace.items() if k!="speech" or cfg["save_transcript"]})
            self.clips=storage.preserve_edits(clips,old); self.selected=None; self.refresh_clips(); self.persist(); self.status.set(f"Найдено фрагментов: {len(clips)}")
            selected=storage.eligible(self.clips,False,cfg["exclude_rejected"])
            if auto and (cfg.get("auto_export") or self.active_batch) and selected: self.export_jobs(selected,quiet=True,cfg_override=cfg,track_override=(export_track,g,mic))
            elif auto:self.finish_queue("done")
        def work(stop):
            cache=FeatureCache(storage.ROOT/"cache",m.path) if cfg["cache"] else None
            trace={}
            clips=core.analyze(m,g,mic,cfg["count"],cfg["length"],cfg["ocr"] or cfg["deep_ocr"],cfg["speech"],cfg["model"],cfg["device"],stop,self.report,self.log,profile=cfg["profile"],adaptive=cfg["adaptive"],deep_ocr=cfg["deep_ocr"],cache=cache,markers=source_markers,preferences=preferences,gpu_decode=cfg["gpu_decode"],min_score=int(cfg["min_score"]),sound_folder=cfg["sound_folder"] or None,sound_threshold=float(cfg["sound_threshold"]),trace=trace.update,speech_language=cfg["speech_language"],max_clip=int(cfg["max_clip"]),ocr_region=cfg["ocr_region"],ocr_step=int(cfg["ocr_step"]),ranker=cfg["ranker"],detect_episodes=cfg["detect_episodes"],fast_audio=cfg["fast_audio"],guard_crosstalk=cfg["guard_crosstalk"],guard_motion=cfg["guard_motion"],smart_context=cfg["smart_context"],use_chapters=cfg["use_chapters"],detect_killfeed=cfg.get("killfeed_scan",True),audit=lambda rows:trace.update({"audit":rows}),)
            return clips,trace
        self.task(work,done)
    def persist(self):
        if not self.media:return
        if not self.active_job:self.manual_review=True
        try:
            if tuple(fingerprint(self.media.path))!=self.track_identity:raise ValueError("Исходник изменился; история не перезаписана")
            storage.remember(self.media.path,self.clips,self.marker_signature);self.refresh_history()
        except (ValueError,OSError) as exc:self.log(str(exc));self.status.set("Правки не сохранены: исходник недоступен или изменился")
    def select_visible(self,key):
        if self.tree.exists(str(key)):self.tree.selection_set(str(key))
        else:self.selected=None
    def undo_edit(self,event=None):
        if event and isinstance(event.widget,(ttk.Entry,ttk.Combobox,tk.Entry,tk.Text)):return
        if self.worker or not self.media:return
        old=self.undo.undo(self.clips)
        if old is not None:
            self.clips=old;self.selected=None;self.refresh_clips();self.persist();self.status.set("Правка отменена")
        return "break"
    def redo_edit(self,event=None):
        if event and isinstance(event.widget,(ttk.Entry,ttk.Combobox,tk.Entry,tk.Text)):return
        if self.worker or not self.media:return
        new=self.undo.redo(self.clips)
        if new is not None:
            self.clips=new;self.selected=None;self.refresh_clips();self.persist();self.status.set("Правка восстановлена")
        return "break"
    def split_clip(self,event=None):
        if event and isinstance(event.widget,(ttk.Entry,ttk.Combobox,tk.Entry,tk.Text)):return
        if self.worker or not self.media or self.selected is None:return
        try:
            if not self.source_unchanged():raise ValueError("Исходник изменился — откройте заново")
            i=self.selected;parts=clipedit.split(self.clips[i],self.seek.get())
            self.undo.push(self.clips);self.clips[i:i+1]=parts
            self.review_filter.set("Все");self.selected=i+1;self.refresh_clips();self.persist()
            self.status.set("Фрагмент разделён • Ctrl+Z отменить / Ctrl+Y повторить")
        except (ValueError,OSError) as exc:messagebox.showerror("Разрез",str(exc))
        return "break"
    def refresh_clips(self):
        self.tree.delete(*self.tree.get_children())
        for i,c in review.visible(self.clips,self.review_filter.get(),self.review_order.get()): self.tree.insert("","end",iid=str(i),tags=("even" if i%2==0 else "odd",),values=(f"{fmt(c.start)}–{fmt(c.end)}",c.score,("★ " if c.favorite else "")+("👍 " if c.rating==1 else "👎 " if c.rating==-1 else "")+c.category+": "+", ".join(c.reasons)))
        if self.selected is not None:self.select_visible(self.selected)
        self.draw_timeline()
    def schedule_timeline_redraw(self,_=None):
        if self.closing:return
        if self._resize_in_progress:
            self._timeline_redraw_pending=True;return
        if self._timeline_redraw_after is not None:
            try:self.root.after_cancel(self._timeline_redraw_after)
            except tk.TclError:pass
        self._timeline_redraw_after=self.root.after(90,self._draw_timeline_debounced)
    def _draw_timeline_debounced(self):
        self._timeline_redraw_after=None
        self.draw_timeline()
    def draw_timeline(self):
        if not hasattr(self,"timeline"):return
        c=self.timeline;c.delete("all");w=max(1,c.winfo_width())
        if not self.media or not self.timeline_view:return
        view=self.timeline_view;self.timeline_scroll.set(*view.fractions())
        def rectangle(a,b,y1,y2,color):
            p=view.interval(a,b,w)
            if p:c.create_rectangle(p[0],y1,max(p[0]+2,p[1]),y2,fill=color,outline="")
        def line(at,y,color):
            if view.visible(at):
                x=view.x(at,w);c.create_line(x,y,x,0,fill=color,width=2)
        for t,at in view.ticks(w):
            c.create_line(t,0,t,62,fill="#30263e")
        for clip in self.clips:
            rectangle(clip.start,clip.end,2,18,"#565064" if clip.rating==-1 else "#c084fc" if clip.favorite else "#6842a4")
        for key,color,base in [("game","#ab78f6",31),("mic","#54c5ed",45),("motion","#65d6a1",59)]:
            for x,value in view.envelope(self.trace.get(key,[]),w):c.create_line(x,base,x,base-value*10,fill=color)
        for marker in self.source_markers+self.trace.get("chapters",[]):line(marker["time"],62,"#fbbf24")
        for hit in self.trace.get("events",[]):line(hit["time"],19,"#f472b6")
        for hit in self.trace.get("killfeed",[]):line(hit["time"],23,"#fbbf24")
        for hit in self.trace.get("episodes",[]):
            if "start" not in hit or "end" not in hit:continue
            rectangle(hit["start"],hit["end"],19,22,"#855329")
            if "focus_start" in hit and "focus_end" in hit:rectangle(hit["focus_start"],hit["focus_end"],19,22,"#fb923c")
        for key,color,y in [("episodes","#fb923c",20),("acoustic","#2dd4bf",24),("speech_reactions","#c4b5fd",26)]:
            for hit in self.trace.get(key,[]):line(hit["time"],y,color)
        for x,at in view.ticks(w):
            if 25<x<w-25:c.create_text(x,69,text=fmt_precise(at) if view.span<=20 else fmt(at),fill=MUTED,font=("Segoe UI",8))
        line(self.seek.get(),62,"#ffffff")
    def zoom_timeline(self,_=None):
        if self.timeline_view:
            self.timeline_view.set_zoom(int(self.timeline_zoom.get().rstrip("×")),self.seek.get())
            self.schedule_timeline_redraw()
    def pan_timeline(self,*args):
        if self.timeline_view:
            self.timeline_view.scroll(*args);self.schedule_timeline_redraw()
    def timeline_click(self,event):
        if not self.timeline_view:return
        at=self.timeline_view.at(event.x,self.timeline.winfo_width())
        self.seek.set(at);self.on_seek(str(at))
    def favorite(self):
        if self.worker or self.selected is None or self.selected>=len(self.clips): return
        self.undo.push(self.clips);clip=self.clips[self.selected]; clip.favorite=not clip.favorite
        selected=self.selected; self.refresh_clips(); self.select_visible(selected); self.persist()
    def select(self,_=None):
        sel=self.tree.selection()
        if not sel: return
        self.selected=int(sel[0]); c=self.clips[self.selected]
        if not self.active_job:self.manual_review=True
        self.start.set(str(c.start)); self.end.set(str(c.end)); at=c.anchor if c.anchor is not None and c.start<=c.anchor<=c.end else c.start; self.seek.set(at)
        self.at.configure(text=fmt_precise(at));
        if self.timeline_view:self.timeline_view.ensure(at)
        self.schedule_timeline_redraw(); self.request_preview(at)
        self.details.configure(state="normal"); self.details.delete("1.0","end"); self.details.insert("end",("Заголовок: "+c.title+"\n" if c.title else "")+" • ".join(c.reasons)+"\n"+(c.transcript or "Нет распознанной речи")); self.details.configure(state="disabled")
    def on_seek(self,value):
        if self.media and not self.active_job:self.manual_review=True
        self.at.configure(text=fmt_precise(float(value)));
        if self.timeline_view:self.timeline_view.ensure(float(value))
        self.schedule_timeline_redraw()
        if getattr(self,"seek_after",None): self.root.after_cancel(self.seek_after)
        def later():
            self.seek_after=None; self.request_preview(float(value))
        self.seek_after=self.root.after(300,later)
    def cancel_preview(self):
        if getattr(self,"preview_stop",None):self.preview_stop.set()
        with getattr(self,"_preview_lock",threading.Lock()):
            self._preview_request=None
    def request_preview(self,at):
        if not self.media:return
        if self._resize_in_progress:
            self._pending_preview_at=float(at);return
        self.preview_id+=1;idx=self.preview_id
        if not self.source_unchanged():
            self.video.configure(image="",text="Исходник изменился. Откройте запись заново.")
            return
        m=self.media;layout,pan=framing.resolve(self.current_clip(),self.cfg["layout"])
        if not self.vertical.get():layout=None
        h=max(180,min(480,self.root.winfo_height()-390));w=max(250,min(640,self.video.winfo_width()-20))
        if layout:w=min(w,round(h*9/16))
        key=preview_cache.key(self.track_identity,at,layout,w,h,pan);cached=self.preview_cache.get(key)
        if cached is not None:
            self.cancel_preview();self.q.put(("preview",idx,cached));return
        with self._preview_lock:
            self._preview_request=(idx,m,at,layout,w,h,pan,key)
            if getattr(self,"preview_stop",None):self.preview_stop.set()
            if self._preview_thread is None or not self._preview_thread.is_alive():
                self._preview_thread=threading.Thread(target=self._preview_loop,name="PulseClipPreview",daemon=True)
                self._preview_thread.start()
    def _preview_loop(self):
        while True:
            with self._preview_lock:
                request=self._preview_request;self._preview_request=None
                if request is None:
                    self._preview_thread=None;return
                idx,m,at,layout,w,h,pan,key=request
                stop=threading.Event();self.preview_stop=stop
            try:
                data=core.preview_png(m,at,stop,layout,w,h,pan)
                core.check_cancel(stop)
                self.preview_cache.put(key,data)
                if idx==self.preview_id and not self.closing:self.q.put(("preview",idx,data))
            except core.Cancelled:pass
            except Exception as e:
                if not stop.is_set():self.log("Предпросмотр: "+str(e))
            finally:
                with self._preview_lock:
                    if self.preview_stop is stop:self.preview_stop=None
    def keyboard_seek(self,event,delta):
        if not self.media:return
        if isinstance(event.widget,(ttk.Entry,ttk.Combobox,tk.Entry,tk.Text)):return
        t=max(0,min(self.media.duration,self.seek.get()+delta));self.seek.set(t);self.on_seek(str(t))
        return "break"
    def render_preview(self):
        if self.worker or not self.media:return
        try:
            a,b=self.bounds();m=self.media
            around=max(a,min(self.seek.get()-1.5,b-3))
            start=around;end=min(b,start+5)
            if end<=start:raise ValueError("Слишком короткий фрагмент")
            cfg=self.cfg.copy();track=self.track(self.audio);g,mi=self.track(self.game),self.track(self.mic)
            mix=(g,mi) if cfg["mix"] and g is not None and mi is not None and g!=mi else None
            source=self.current_clip();effective,pan=framing.resolve(source,cfg["layout"])
            self.stop_player()
            if self.preview_file:
                try:Path(self.preview_file).unlink(missing_ok=True)
                except OSError:pass
            path=storage.ROOT/"preview"/f"preview_{time.time_ns()}.mp4";self.preview_file=path
            def work(stop):
                core.export(m,start,end,path,effective,track,cfg["nvenc"],stop,self.report,self.log,segments=source.segments if source else [],subtitles=cfg["subtitles"],mix_tracks=mix,game_gain=float(cfg["game_gain"]),mic_gain=float(cfg["mic_gain"]),fps=int(cfg["fps"]),caption_style=cfg["caption_style"],caption_words=cfg["caption_words"],quality="fast",fade=cfg["fade"],resolution=cfg["resolution"],caption_position=cfg["caption_position"],title_duration=int(cfg["title_duration"]),title=editing.suggested_title(source) if cfg["auto_title"] else source.title if source else "",position=pan,audio_profile=cfg["audio_profile"],loudness_target=cfg["loudness_target"],mic_track=mi,verify_decode=cfg["verify_decode"],brand=cfg["brand"])
                return path
            def done(p):
                self.preview_file=p
                self.player=core.spawn([core.binary("ffplay"),"-autoexit","-x","360","-y","640","-window_title","PulseClip • Preview 9:16",p],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                self.status.set("Пробный ролик • быстрый профиль")
            self.task(work,done)
        except Exception as e:messagebox.showerror("Предпросмотр",str(e))
    def bounds(self):
        if not self.media: raise ValueError("Откройте запись")
        a,b=parse(self.start.get()),parse(self.end.get()); core.validate_clip(self.media,a,b); return a,b
    def update_bounds(self):
        if self.worker: return
        try:
            a,b=self.bounds()
            if self.selected is not None:
                self.undo.push(self.clips);c=self.clips[self.selected]; c.start=a;c.end=b;c.bounds_edited=True
                if not c.captions_edited:
                    c.segments=review.available_speech(self.trace,self.clips,a,b);c.transcript=" ".join(x["text"] for x in c.segments)
                self.refresh_clips(); self.persist()
            self.seek.set(a); self.request_preview(a)
        except Exception as e: messagebox.showerror("Границы",str(e))
    def manual(self):
        if self.worker: return
        try:
            a,b=self.bounds();self.undo.push(self.clips);segments=review.available_speech(self.trace,self.clips,a,b); self.clips.append(core.Clip(a,b,0,["Добавлено вручную"],transcript=" ".join(x["text"] for x in segments),segments=segments,category="Ручная метка",manual=True,bounds_edited=True)); self.refresh_clips(); self.select_visible(len(self.clips)-1); self.persist()
        except Exception as e: messagebox.showerror("Фрагмент",str(e))
    def remove(self):
        if self.worker or self.selected is None: return
        self.undo.push(self.clips);self.clips.pop(self.selected); self.selected=None; self.refresh_clips(); self.persist()
    def stop_player(self):
        player=self.player;self.player=None
        if player and player.poll() is None:
            try:player.terminate()
            except OSError:pass
    def play(self):
        try:
            a,b=self.bounds();self.stop_player()
            self.player=core.spawn([core.binary("ffplay"),"-loglevel","error","-nostats","-autoexit","-threads","2","-vf","scale=1280:-2","-ss",str(a),"-t",str(b-a),"-window_title","PulseClip • Preview",self.media.path],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            self.status.set("Воспроизведение в отдельном окне FFplay")
        except Exception as e: messagebox.showerror("Воспроизведение",str(e))
    def export_one(self):
        try:
            a,b=self.bounds()
            source=self.clips[self.selected] if self.selected is not None and self.selected<len(self.clips) else None
            segments=source.segments if source and source.captions_edited else review.available_speech(self.trace,self.clips,a,b)
            c=replace(source,start=a,end=b,segments=segments) if source else core.Clip(a,b,0,[],segments=segments)
            self.export_jobs([c])
        except Exception as e: messagebox.showerror("Экспорт",str(e))
    def export_all(self):
        clips=storage.eligible(self.clips,self.only_favorites.get(),self.cfg["exclude_rejected"])
        if clips: self.export_jobs(clips)
        else: self.status.set("Нет выбранных клипов для экспорта")
    def montage(self):
        if self.worker or not self.media:return
        clips=storage.eligible(self.clips,self.only_favorites.get(),self.cfg["exclude_rejected"])
        if not clips:self.status.set("Нет выбранных клипов");return
        budget=int(self.cfg["montage_budget"])
        try:review.montage_plan(clips,budget)
        except ValueError as e:messagebox.showerror("Общий ролик",str(e));return
        win=tk.Toplevel(self.root);win.title("План общего ролика");win.configure(bg=BG);win.geometry("850x540");win.minsize(580,400);win.transient(self.root);win.grab_set()
        head=ttk.Frame(win,padding=12);head.pack(fill="x")
        ttk.Label(head,text="Порядок фрагментов").pack(side="left")
        order=tk.StringVar(value="По времени")
        combo=ttk.Combobox(head,textvariable=order,values=["По времени","Сильный момент первым"],state="readonly",width=24);combo.pack(side="left",padx=8)
        summary=tk.StringVar();ttk.Label(head,textvariable=summary).pack(side="right")
        frame=ttk.Frame(win,padding=(12,0));frame.pack(fill="both",expand=True)
        tree=ttk.Treeview(frame,columns=("position","bounds","score","reason"),show="headings",selectmode="browse")
        for key,label,width in [("position","Порядок",75),("bounds","Источник",150),("score","Балл",60),("reason","Решение",290)]:
            tree.heading(key,text=label);tree.column(key,width=width,stretch=key=="reason")
        sb=ttk.Scrollbar(frame,command=tree.yview);tree.configure(yscrollcommand=sb.set);sb.pack(side="right",fill="y");tree.pack(fill="both",expand=True)
        footer=ttk.Frame(win,padding=12);footer.pack(fill="x")
        plan={}
        def refresh(*_):
            nonlocal plan
            plan=review.montage_plan(clips,budget,"hook" if order.get()=="Сильный момент первым" else "chronological")
            tree.delete(*tree.get_children())
            for row in sorted(plan["decisions"],key=lambda r:(r["position"] is None,r["position"] or r["index"])):
                c=clips[row["index"]];tree.insert("","end",values=(row["position"] or "—",f"{fmt(c.start)}–{fmt(c.end)}",c.score,row["reason"]))
            summary.set(f"{len(plan['selected'])} клипов • {plan['duration']:.1f} с"+(f" / {budget} с" if budget else ""))
            render.configure(state="normal" if plan["selected"] else "disabled")
        def export():
            chosen=[clips[i] for i in plan["selected"]]
            win.destroy()
            if chosen:self.export_jobs(chosen,combine=True)
        ttk.Button(footer,text="Назад",command=win.destroy).pack(side="left")
        render=ttk.Button(footer,text="Экспортировать общий ролик",style="Accent.TButton",command=export);render.pack(side="right")
        combo.bind("<<ComboboxSelected>>",refresh);refresh()
    def run_saved_plan(self,plan):
        m=self.media
        self.status.set("Восстановление сохранённого плана экспорта")
        def done(files):
            self.status.set(f"Готово: {len(files)} видео → {plan['out']}");self.refresh_catalog()
            self.finish_queue("done")
        self.task(lambda stop:jobs.run(m,plan,stop,self.report,self.log),done)
    def export_jobs(self,bounds,quiet=False,combine=False,cfg_override=None,track_override=None):
        if self.worker or not self.media: return
        if not self.source_unchanged():
            self.status.set("Запись изменилась. Откройте её заново.")
            if quiet:self.finish_queue("failed","Исходник изменился после открытия")
            return
        m=self.media; cfg=(cfg_override or self.cfg).copy()
        track,g,mi=track_override if track_override is not None else (self.track(self.audio),self.track(self.game),self.track(self.mic))
        mix=None
        if cfg["mix"]:
            if g is None or mi is None or g==mi:
                self.log("Микс недоступен: выберите две разные дорожки; используется дорожка экспорта.")
            else: mix=(g,mi)
        if cfg["audio_profile"]=="duck" and mix is None:self.log("Приглушение игры требует двух дорожек и включённого микса; для одиночного микрофона применяется только обработка речи.")
        out=Path(cfg["output"]); stamp=time.strftime("%Y%m%d_%H%M%S")+f"_{time.time_ns()%1000000:06d}"
        if cfg["auto_title"]:bounds=[replace(c,title=editing.suggested_title(c)) for c in bounds]
        options=dict(subtitles=cfg["subtitles"],mix_tracks=mix,game_gain=float(cfg["game_gain"]),mic_gain=float(cfg["mic_gain"]),fps=int(cfg["fps"]),caption_style=cfg["caption_style"],caption_words=cfg["caption_words"],srt=cfg["srt"],quality=cfg["quality"],fade=cfg["fade"],resolution=cfg["resolution"],caption_position=cfg["caption_position"],title_duration=int(cfg["title_duration"]),audio_profile=cfg["audio_profile"],loudness_target=cfg["loudness_target"],mic_track=mi,verify_decode=cfg["verify_decode"],brand=cfg["brand"])
        if quiet and self.active_job and not combine:
            plan=jobs.create_plan(m,bounds,out,cfg["layout"],track,cfg["nvenc"],options,cfg["report"])
            storage.store_plan(m.path,plan);self.run_saved_plan(plan);return
        def make_report(files,combined=False):
            try:reporting.write_report(out/f"{Path(m.path).stem[:55]}_{stamp}_report.json",m.path,bounds,files,combined)
            except (OSError,ValueError) as e:self.log("Отчёт не сохранён: "+str(e))
        def work(stop):
            files=[];nvenc=cfg["nvenc"]
            if combine:
                dst=out/f"{Path(m.path).stem[:65]}_{stamp}_montage.mp4"
                files=[core.export_montage(m,bounds,dst,cfg["layout"],track,nvenc,stop,self.report,self.log,**options)]
                catalog.register(files[0],m.path,"montage",log=self.log)
                if cfg["report"]:make_report(files,True)
                return files
            for i,clip in enumerate(bounds):
                a,b=clip.start,clip.end;effective,pan=framing.resolve(clip,cfg["layout"])
                if quiet:
                    st=Path(m.path).stat()
                    payload=[m.path,st.st_size,st.st_mtime_ns,a,b,cfg["layout"],track,options,clip.segments,clip.title,effective,pan]
                    digest=hashlib.sha256(json.dumps(payload,ensure_ascii=False,sort_keys=True).encode()).hexdigest()[:14]
                    dst=out/f"{Path(m.path).stem[:55]}_auto_{digest}.mp4"
                    if dst.exists():
                        old=core.probe(dst,stop)
                        if (old.width,old.height)!=((720,1280) if cfg["resolution"]=="720" else (1080,1920)) or abs(old.duration-(b-a))>.6:
                            raise core.MediaError("Неполный автоматический клип: "+str(dst)+" — переместите его перед повтором")
                        catalog.register(dst,m.path,"clip","recovered",clip,self.log)
                        files.append(str(dst));self.log("Повтор: готовый клип уже существует "+str(dst));continue
                else:dst=out/f"{Path(m.path).stem[:65]}_{stamp}_{i+1:02d}.mp4"
                encoder=core.export(m,a,b,dst,effective,track,nvenc,stop,lambda p,s:self.report((i+p)/len(bounds),f"{i+1}/{len(bounds)} • {s}"),self.log,segments=clip.segments,title=clip.title,position=pan,**options)
                if encoder=="libx264":nvenc=False
                catalog.register(dst,m.path,"clip",encoder,clip,self.log)
                files.append(str(dst)); self.log("Экспорт: "+str(dst))
            if cfg["report"]:make_report(files)
            return files
        def done(files):
            self.status.set(f"Готово: {len(files)} видео → {out}");self.refresh_catalog()
            if quiet:self.finish_queue("done")
            else: messagebox.showinfo("Экспорт",f"Сохранено {len(files)} видео в:\n{out}")
        self.task(work,done)
    def watch(self):
        if self.closing:return
        try:
            folder=Path(self.cfg["watch"]).resolve() if self.cfg["auto"] and self.cfg["watch"] else None
            if folder:
                for p in self.watcher.scan(folder):
                    if p==self.active_job:continue
                    if storage.stored(p) is None:storage.enqueue(p)
                    self.watcher.mark(p)
            rows=storage.queue_rows();manual=storage.manual_pending()
            if queuepolicy.can_dispatch(worker=bool(self.worker),active_job=bool(self.active_job),paused=self.pause_queue.get(),modal=bool(self.root.grab_current()),protect=self.cfg["protect_review"],manual_review=self.manual_review,studio_visible=self.tabs.index(self.tabs.select())==0):
                # Explicit user-selected batches work without enabling OBS monitoring.
                for p,_,_,state,*_ in rows:
                    if state!="pending":continue
                    is_batch=p in manual
                    if not is_batch and (not folder or Path(p).parent!=folder):continue
                    if not Path(p).is_file():
                        storage.fail_missing(p);continue
                    ready=self.batch_watcher.observe(p) if is_batch else self.watcher.is_ready(p)
                    if ready and is_batch:storage.enqueue(p,manual=True)
                    if ready and storage.claim(p):
                        self.active_job=p;self.active_batch=is_batch;self.load(p,auto=True);break
            self.refresh_queue()
        except Exception as e:
            self.log("Очередь: "+str(e));self.finish_queue("failed",str(e))
        self.root.after(4000,self.watch)
    def poll(self):
        try:
            with self._progress_lock:latest=self._progress_latest;self._progress_latest=None
            if latest is not None:
                p,description=latest;self.progress.set(max(0,min(1,p)));self.percent.configure(text=f"{max(0,min(1,p)):.0%}");self.status.set(description)
            processed=0;deadline=time.perf_counter()+.012
            while processed<60 and time.perf_counter()<deadline:
                try:event=self.q.get_nowait()
                except queue.Empty:break
                processed+=1;kind=event[0]
                if kind=="ui_query":
                    _,name,serial,result,elapsed=event
                    if not self.closing and self._ui_query_serial.get(name)==serial:
                        getattr(self,"_apply_"+name+"_rows")(result)
                        if elapsed>=0.5:self.log(f"Фоновое обновление {name}: {elapsed:.2f} с")
                elif kind=="ui_query_error":
                    _,name,serial,error,elapsed=event
                    if not self.closing and self._ui_query_serial.get(name)==serial:
                        self.log(f"{name}: {error}")
                elif kind=="progress": self.progress.set(max(0,min(1,event[1]))); self.percent.configure(text=f"{max(0,min(1,event[1])):.0%}"); self.status.set(event[2])
                elif kind=="log":
                    self.logs.configure(state="normal"); self.logs.insert("end",event[1]+"\n")
                    # Keep the widget bounded during multi-hour jobs. The full
                    # rotating log remains on disk for diagnostics.
                    lines=int(self.logs.index("end-1c").split(".")[0])
                    if lines>1200:self.logs.delete("1.0",f"{lines-900}.0")
                    self.logs.see("end"); self.logs.configure(state="disabled")
                elif kind=="preview" and event[1]==self.preview_id:
                    self.image=tk.PhotoImage(data=base64.b64encode(event[2])); self.video.configure(image=self.image,text="",height=0)
                elif kind in ("done","cancel","error"):
                    self.worker=None; self.stop=None
                    if kind=="done":
                        if not self.closing:event[1](event[2])
                        else:self.finish_queue("pending","Приостановлено при закрытии программы")
                    elif kind=="cancel":
                        self.status.set("Отменено");self.finish_queue("pending" if self.closing else "cancelled","Приостановлено при закрытии программы" if self.closing else "")
                    else:
                        self.status.set("Ошибка • подробности в журнале")
                        if self.active_job:self.finish_queue("pending" if self.closing else "failed",event[1])
                        elif not self.closing:messagebox.showerror("PulseClip AI",event[1])
        except queue.Empty: pass
        except Exception as e: self.log(traceback.format_exc()); self.status.set("Ошибка интерфейса: "+str(e));self.finish_queue("failed",str(e))
        self.root.after(100,self.poll)
    def close(self):
        self.closing=True
        if self.stop: self.stop.set()
        self.cancel_preview()
        self.stop_player()
        if self._resize_after is not None:
            try:self.root.after_cancel(self._resize_after)
            except tk.TclError:pass
        if self._timeline_redraw_after is not None:
            try:self.root.after_cancel(self._timeline_redraw_after)
            except tk.TclError:pass
        if self.worker and self.worker.is_alive(): self.status.set("Завершение операции…"); self.root.after(200,self.close); return
        if self.active_job:self.finish_queue("pending","Приостановлено при закрытии программы")
        if self.preview_file:
            try:Path(self.preview_file).unlink(missing_ok=True)
            except OSError:pass
        for handler in list(self.logger.handlers):self.logger.removeHandler(handler);handler.close()
        self.root.destroy()
def enable_windows_dpi_awareness():
    """Ask Windows for per-monitor-v2 DPI before creating the Tk window."""
    if os.name!="nt":return False
    try:
        import ctypes
        if ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return True
    except (AttributeError,OSError):pass
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return True
    except (AttributeError,OSError):pass
    try:
        import ctypes
        return bool(ctypes.windll.user32.SetProcessDPIAware())
    except (AttributeError,OSError):return False

def main():
    enable_windows_dpi_awareness()
    with storage.instance_lock() as acquired:
        root=tk.Tk()
        if not acquired:
            root.withdraw();messagebox.showinfo("PulseClip AI","Программа уже запущена");root.destroy();return
        App(root);root.mainloop()
if __name__=="__main__": main()
