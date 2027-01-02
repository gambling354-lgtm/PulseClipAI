"""PulseClip Studio: deliberately small native UI, separate media worker process."""
from __future__ import annotations
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog
import os, sys, time, threading, queue, subprocess, traceback, math
from pathlib import Path
from dataclasses import asdict, replace
from . import core, storage, playerkills, studio_prefs, __version__
from .studio_process import Job
from .preview_cache import PreviewCache
from .preview_geometry import fit_box
from .embedded_player import EmbeddedSession
from .trim_editor import TrimTimeline
from .studio_tools import StudioTools
from .review import UndoStack

BG="#0e0b15"; PANEL="#15111e"; FIELD="#262034"; TEXT="#f8f5ff"; MUTED="#a99dbd"; PURPLE="#8051e8"; EDGE="#3b2e51"; CARD="#21192e"; GREEN="#80ddb1"
MODES={"Авто: K/D/A → активность":"auto","Только мои убийства (K/D/A)":"ocr","Журнал матча • мои убийства":"match","Активность / реакции":"heuristic","Убийства + драки + голос (рекомендуемый)":"hybrid","Убийства + голосовые реакции":"voice_hybrid","Только голосовые реакции":"reactions","Расширенный: K/D/A + HP + голос":"smart","Журнал Dota GSI / OBS":"gsi"}
LAYOUTS={"Весь экран игры":"fit","Кадр по центру":"crop","Двойной кадр":"dual","Обзор + автодвижение":"smart_dual","Автокроп 9:16":"follow"}

def stamp(t):
    return f"{int(t)//60:02d}:{int(t)%60:02d}"
def parse_time(value):
    v=str(value).strip().replace(",",".")
    parts=v.split(":")
    if len(parts)>3:raise ValueError("Время: секунды или ММ:СС")
    result=0.
    for p in parts:result=result*60+float(p)
    return result

class Studio(StudioTools):
    def __init__(self,root):
        self.root=root;self.gsi_bridge=None;self.media=None;self.identity=None;self.clips=[];self.roi=None;self.match=None
        self.undo_stack=UndoStack(30);self.draft_undo=[];self.draft_redo=[];self.trim_originals={};self.edit_index=None;self.trim_visible=True
        self.job=None;self.done=None;self.failed=None;self.analysis_had_previous=False;self.kda_gaps=[];self.fresh_kda=False;self.preview_job=None;self.preview_serial=0;self.preview_after=None;self.player=None;self.player_generation=0;self.embedded=None;self.resize_after=None;self.preview_box=None;self.playback_stopping=0.;self.playback_error=False;self.play_after_stop=False
        self.closed=False;self.closing=False;self.photo=None;self.roi_item=None;self.roi_mode=False;self.drag=None;self.current_preview=None
        self.watch_folder="";self.watch_generation=0;self.watch_notify=queue.Queue();self.watch_stop=threading.Event();self.ready_obs=[];self.auto_attempted=set();self.mix_proxy=None
        self.prefs=studio_prefs.validate({});self.prefs_queue=queue.Queue(maxsize=1);self.prefs_stop=threading.Event();self.diag_job=None;self.update_job=None;self.update_hint=tk.StringVar(value="");self.hardware={};self.prefs_done=threading.Event();self.preview_cache=PreviewCache(max_bytes=48*1024*1024,max_items=48);self.preview_key=None
        self.slider_lock=False;self.scrubbing=False;self.full_preview=tk.BooleanVar(value=False);self.image_origin=(0,0);self.canvas_image=None;self.profile_roi=None;self.photo_full=None;self.photo_small=None
        self.stats_text=tk.StringVar(value="0 фрагментов");self.gpu_text=tk.StringVar(value="Проверка системы…")
        self.kda_text=tk.StringVar(value="K/D/A: ожидает анализа")
        self.duration_text=tk.StringVar(value="—");self.volume=tk.IntVar(value=80);self.export_text=tk.StringVar(value="1080×1920 • 60 FPS")
        self.status=tk.StringVar(value="Откройте завершённую запись OBS");self.src=tk.StringVar(value="Запись не выбрана");self.info=tk.StringVar(value="—")
        self.mode=tk.StringVar(value=list(MODES)[1]);self.layout=tk.StringVar(value=next(iter(LAYOUTS)));self.nvenc=tk.BooleanVar(value=True)
        self.speech=tk.BooleanVar(value=False);self.subtitles=tk.BooleanVar(value=False);self.game=tk.StringVar(value="Нет");self.mic=tk.StringVar(value="Нет")
        self.start=tk.StringVar(value="0");self.end=tk.StringVar(value="0");self.at=tk.StringVar(value="0");self.trim_status=tk.StringVar(value="Выберите клип")
        self.output=tk.StringVar(value=str(Path.home()/"Videos"/"PulseClip"))
        self.match_info=tk.StringVar(value="Не выбран");self.roi_info=tk.StringVar(value="Автопоиск");self.watch_info=tk.StringVar(value="OBS: не подключён")
        self.percent=tk.DoubleVar(value=0);self.progress_text=tk.StringVar(value="—");self.job_started=0.;self.notes=tk.StringVar(value="Выберите запись и запустите анализ.")
        self.logq=queue.Queue();self.heartbeat=time.monotonic();self._watchdog_stop=threading.Event()
        threading.Thread(target=self._diagnostics,daemon=True).start()
        threading.Thread(target=self._watch_loop,daemon=True).start()
        self.build();self.root.protocol("WM_DELETE_WINDOW",self.close);self.root.after(70,self.poll)
        threading.Thread(target=self._prefs_writer,daemon=True).start()
        self.status.set("Загружаем настройки…");self.start_job({"kind":"preferences"},self.apply_prefs)
        self.diag_job=Job({"kind":"diagnostics"})
    def style(self):
        self.root.configure(bg=BG);self.root.option_add("*Font",("Segoe UI",10));s=ttk.Style(self.root)
        s.theme_use("clam")
        s.configure(".",background=PANEL,foreground=TEXT,font=("Segoe UI",10))
        s.configure("TFrame",background=PANEL);s.configure("Shell.TFrame",background=BG);s.configure("TLabel",background=PANEL,foreground=TEXT)
        s.configure("TButton",background=FIELD,foreground=TEXT,padding=(7,2),borderwidth=0,relief="flat",font=("Segoe UI",10,"bold"))
        s.map("TButton",background=[("active",EDGE),("disabled",PANEL)],foreground=[("disabled",MUTED)])
        s.configure("Accent.TButton",background=PURPLE,foreground="#ffffff",padding=(10,3),font=("Segoe UI",10,"bold"))
        s.map("Accent.TButton",background=[("active","#9660f0"),("disabled",EDGE)])
        s.configure("Muted.TLabel",foreground=MUTED);s.configure("Title.TLabel",font=("Segoe UI",20,"bold"))
        s.configure("Card.TFrame",background=CARD)
        s.configure("Card.TLabel",background=CARD,foreground=MUTED,font=("Segoe UI",10))
        s.configure("Metric.TLabel",background=CARD,foreground=TEXT,font=("Segoe UI",15,"bold"))
        s.configure("Green.TLabel",background=CARD,foreground=GREEN,font=("Segoe UI",10,"bold"))
        s.configure("Header.TLabel",font=("Segoe UI",12,"bold"))
        s.configure("TEntry",fieldbackground=FIELD,foreground=TEXT,insertcolor=TEXT,borderwidth=1,lightcolor=EDGE,darkcolor=EDGE,bordercolor=EDGE)
        s.configure("Vertical.TScrollbar",background=FIELD,troughcolor=BG,bordercolor=EDGE,arrowcolor=MUTED,lightcolor=FIELD,darkcolor=FIELD)
        s.configure("Horizontal.TScale",background=PURPLE,troughcolor=FIELD,bordercolor=EDGE,lightcolor=PURPLE,darkcolor=PURPLE)
        s.configure("TCombobox",fieldbackground=FIELD,foreground=TEXT,arrowcolor=TEXT,background=FIELD,lightcolor=EDGE,darkcolor=EDGE,bordercolor=EDGE)
        s.map("TCombobox",fieldbackground=[("readonly",FIELD)],foreground=[("readonly",TEXT)])
        s.configure("Treeview",background=BG,fieldbackground=BG,foreground=TEXT,rowheight=32,borderwidth=0,lightcolor=BG,darkcolor=BG,bordercolor=BG,font=("Segoe UI",11))
        s.configure("Treeview.Heading",background=FIELD,fieldbackground=FIELD,foreground=MUTED,font=("Segoe UI",10,"bold"),relief="flat",padding=(6,4),borderwidth=0,lightcolor=FIELD,darkcolor=FIELD,bordercolor=FIELD)
        s.map("Treeview.Heading",background=[("active",EDGE),("pressed",EDGE),("!disabled",FIELD)],foreground=[("active",TEXT),("!disabled",MUTED)])
        s.map("Treeview",background=[("selected",PURPLE)],foreground=[("selected","white")])
        s.configure("TCheckbutton",background=PANEL,foreground=TEXT)
        s.configure("TMenubutton",background=FIELD,foreground=TEXT,arrowcolor=MUTED,bordercolor=EDGE,lightcolor=EDGE,darkcolor=EDGE,relief="flat",padding=(7,2))
        s.map("TMenubutton",background=[("active",EDGE),("pressed",EDGE)])
        s.configure("Horizontal.TProgressbar",background=PURPLE,troughcolor=FIELD,borderwidth=0,lightcolor=PURPLE,darkcolor=PURPLE,thickness=9)
        s.configure("TLabelframe",background=PANEL,foreground=TEXT,bordercolor=EDGE)
        s.configure("TLabelframe.Label",background=PANEL,foreground=MUTED)
        self._rounded_styles(s)
        self.root.option_add("*TCombobox*Listbox.background",FIELD);self.root.option_add("*TCombobox*Listbox.foreground",TEXT)
    def _rounded_styles(self,s):
        """Cached nine-slice rounded surfaces; no per-resize image generation."""
        import math
        self.theme_images={}
        def surface(key,fill,border=None):
            n=16;r=5
            pic=tk.PhotoImage(master=self.root,width=n,height=n)
            for y in range(n):
                dy=max(r-y-1,0,y-(n-r))
                inset=max(0,r-int(math.sqrt(max(0,r*r-dy*dy)))) if dy else 0
                pic.put(border or fill,to=(inset,y,n-inset,y+1))
                if border and 1<=y<n-1 and inset+1<n-inset-1:
                    pic.put(fill,to=(inset+1,y,n-inset-1,y+1))
            self.theme_images[key]=pic
            return pic
        try:
            for name,colors in (("normal",(FIELD,EDGE,"#322641",PANEL)),("accent",(PURPLE,"#9d78fa","#7040d5",EDGE)),("card",(CARD,CARD,CARD,CARD))):
                normal=surface(name,colors[0],colors[1] if name=="normal" else None)
                active=surface(name+"hover",colors[1]);pressed=surface(name+"press",colors[2]);disabled=surface(name+"off",colors[3])
                element="Pulse."+name+".border"
                s.element_create(element,"image",normal,("disabled",disabled),("pressed",pressed),("active",active),border=5,sticky="nsew")
                if name=="card":
                    s.layout("Card.TFrame",[(element,{"sticky":"nsew"})]);s.configure("Card.TFrame",background=PANEL)
                else:
                    style="Accent.TButton" if name=="accent" else "TButton"
                    s.layout(style,[(element,{"sticky":"nsew","children":[("Button.padding",{"sticky":"nsew","children":[("Button.label",{"sticky":"nsew"})]})]})]);s.configure(style,background=PANEL);s.map(style,background=[("active",PANEL),("disabled",PANEL)])
            try:
                def solid(key,w,h,color):
                    img=tk.PhotoImage(master=self.root,width=w,height=h);img.put(color,to=(0,0,w,h));self.theme_images[key]=img;return img
                rail=solid("scrollrail",9,16,"#1b1525")
                thumb=solid("scrollthumb",9,26,"#4d3e64")
                hot=solid("scrollhot",9,26,"#8051e8")
                s.element_create("Pulse.Scroll.trough","image",rail,sticky="nsew")
                s.element_create("Pulse.Scroll.thumb","image",thumb,("active",hot),("pressed",hot),border=3,sticky="ns")
                s.layout("Vertical.TScrollbar",[("Pulse.Scroll.trough",{"sticky":"ns","children":[("Pulse.Scroll.thumb",{"sticky":"nswe","expand":1})]})])
                slider=surface("scaleDot", "#9d78fa")
                track=solid("scaleRail",24,7,"#332841")
                s.element_create("Pulse.Scale.trough","image",track,border=2,sticky="ew")
                s.element_create("Pulse.Scale.slider","image",slider,sticky="")
                s.layout("Horizontal.TScale",[("Pulse.Scale.trough",{"sticky":"ew","children":[("Pulse.Scale.slider",{"side":"left","sticky":""})]})])
            except tk.TclError:pass
        except tk.TclError:
            # Standard ttk theme remains available on older Tk builds.
            pass
    def button(self,parent,text,command,*,accent=False,action=True):
        b=ttk.Button(parent,text=text,command=command,width=0,style="Accent.TButton" if accent else "TButton")
        if action:self.actions.append(b)
        return b
    def layout_id(self):return LAYOUTS.get(self.layout.get(),"fit")
    def build(self):
        self.actions=[];self.style();r=self.root;r.title("PulseClip AI • Studio "+__version__);r.geometry("1440x900");r.minsize(1120,780)
        try:
            asset=Path(getattr(sys,"_MEIPASS",Path(__file__).resolve().parents[1]))/("assets" if getattr(sys,"frozen",False) else "installer")/"pulseclip.png"
            self.brand_image=tk.PhotoImage(file=str(asset)).subsample(3,3);r.iconphoto(True,self.brand_image)
        except (OSError,tk.TclError):self.brand_image=None
        outer=ttk.Frame(r,padding=14,style="Shell.TFrame");outer.pack(fill="both",expand=True)
        header=ttk.Frame(outer);header.pack(fill="x",pady=(0,6))
        if self.brand_image:ttk.Label(header,image=self.brand_image).pack(side="left",padx=(0,9))
        brand=ttk.Frame(header);brand.pack(side="left")
        ttk.Label(brand,text="PulseClip AI",style="Title.TLabel",font=("Segoe UI",19,"bold")).pack(anchor="w")
        ttk.Label(brand,text="СТУДИЯ МОМЕНТОВ  •  "+__version__,style="Muted.TLabel").pack(anchor="w")
        self.button(header,"Открыть запись",self.open,accent=True).pack(side="right")
        self.button(header,"История",self.history).pack(side="right",padx=5)
        self.button(header,"Папка OBS",self.choose_watch).pack(side="right",padx=5)
        self.button(header,"GSI / OBS",self.gsi_dialog,action=False).pack(side="right",padx=5)
        self.button(header,"Настройки",self.settings_dialog).pack(side="right",padx=5)
        self.update_badge=ttk.Button(header,textvariable=self.update_hint,command=self.update_dialog,style="Accent.TButton")
        info=ttk.Frame(outer,style="Card.TFrame",padding=(10,6));info.pack(fill="x",pady=(0,6))
        infoline=ttk.Frame(info,style="Card.TFrame");infoline.pack(fill="x")
        ttk.Label(infoline,textvariable=self.src,style="Metric.TLabel",font=("Segoe UI",12,"bold")).pack(side="left",anchor="w")
        self.button(infoline,"Очередь OBS",self.obs_list).pack(side="right")
        metrics=ttk.Frame(info,style="Card.TFrame");metrics.pack(fill="x",pady=(3,0))
        for var,style in ((self.stats_text,"Metric.TLabel"),(self.kda_text,"Card.TLabel"),(self.gpu_text,"Card.TLabel"),(self.watch_info,"Card.TLabel")):
            ttk.Label(metrics,textvariable=var,style=style,font=("Segoe UI",10,"bold") if var is self.stats_text else ("Segoe UI",9)).pack(side="left",padx=(0,16))
        settings=ttk.Frame(outer);settings.pack(fill="x")
        ttk.Label(settings,text="Режим анализа").pack(side="left",padx=(0,6))
        self.mode_box=ttk.Combobox(settings,textvariable=self.mode,values=list(MODES),state="readonly",width=34);self.mode_box.pack(side="left")
        self.button(settings,"Импорт матча",self.import_match).pack(side="left",padx=6)
        ttk.Label(settings,textvariable=self.match_info,style="Muted.TLabel",width=15).pack(side="left")
        kda=ttk.Menubutton(settings,text="K/D/A ▾",width=10);kda.pack(side="left",padx=4)
        menu=tk.Menu(kda,tearoff=False,bg=FIELD,fg=TEXT,activebackground=PURPLE)
        for label,fn in (("Автопоиск по кадру",self.auto_kda),("Выделить область",self.calibrate),("Проверить OCR",self.check_kda),("Интервалы на проверку",self.kda_gap_dialog),("Сбросить область",self.reset_roi),("Пересчитать OCR с нуля",self.recompute_kda),("Тест 30 сек",self.diagnostic_clip)):
            menu.add_command(label=label,command=lambda f=fn:f() if not self.job else None)
        kda.configure(menu=menu)
        self.analyze_btn=self.button(settings,"Найти моменты",self.analyze,accent=True);self.analyze_btn.pack(side="right")
        tracks=ttk.Frame(outer);tracks.pack(fill="x",pady=(4,6))
        ttk.Label(tracks,text="Игра").pack(side="left")
        self.game_box=ttk.Combobox(tracks,textvariable=self.game,state="readonly",width=24,values=["Нет"]);self.game_box.pack(side="left",padx=5)
        ttk.Label(tracks,text="Микрофон").pack(side="left")
        self.mic_box=ttk.Combobox(tracks,textvariable=self.mic,state="readonly",width=24,values=["Нет"]);self.mic_box.pack(side="left",padx=5)
        for box in (self.game_box,self.mic_box):box.bind("<<ComboboxSelected>>",lambda e:self.timeline.set_waveforms(5,[]))
        ttk.Checkbutton(tracks,text="Фразы (Whisper, опционально)",variable=self.speech).pack(side="left",padx=10)
        self.button(tracks,"Микшер",self.mixer_dialog).pack(side="left",padx=3)
        self.cancel_btn=self.button(tracks,"Отмена",self.cancel,action=False);self.cancel_btn.pack(side="right");self.cancel_btn.state(["disabled"])
        body=ttk.Panedwindow(outer,orient="horizontal");body.pack(fill="both",expand=True);self.body=body
        left=ttk.Frame(body,padding=(0,0,10,0));right=ttk.Frame(body,padding=(10,0,0,0));body.add(left,weight=3);body.add(right,weight=6)
        left_header=ttk.Frame(left);left_header.pack(fill="x",pady=(0,7))
        ttk.Label(left_header,text="Найденные моменты",style="Header.TLabel").pack(side="left")
        self.button(left_header,"Монтаж",self.toggle_trim,action=False).pack(side="right")
        self.button(left_header,"Собрать",lambda:self.choose_collection()).pack(side="right",padx=3)
        table=ttk.Frame(left);table.pack(fill="both",expand=True);self.trim_table=table
        self.tree=ttk.Treeview(table,columns=("span","len","score","kind"),show="headings",selectmode="browse")
        for col,label,w in (("span","Время",117),("len","Длина",65),("score","Баллы",58),("kind","Событие",215)):
            self.tree.heading(col,text=label);self.tree.column(col,width=w,minwidth=50,stretch=col=="kind")
        self.tree.tag_configure("even",background="#171221")
        self.tree.tag_configure("odd",background="#1d1728")
        self.tree.tag_configure("kill",foreground="#d5baff")
        self.tree.tag_configure("candidate",foreground="#c7bed7")
        self.tree.tag_configure("approved",foreground="#8ce5b5")
        self.tree.tag_configure("rejected",foreground="#877c95")
        self.sort_reverse={}
        for col in ("span","len","score","kind"):self.tree.heading(col,command=lambda c=col:self.sort_tree(c))
        self.tree.bind("<Button-3>",self.review_menu)
        sc=ttk.Scrollbar(table,orient="vertical",command=self.tree.yview);self.tree.configure(yscrollcommand=sc.set)
        self.tree.pack(side="left",fill="both",expand=True);sc.pack(side="right",fill="y");self.tree.bind("<<TreeviewSelect>>",self.select)
        self.tree.bind("<Double-1>",lambda e:self.play())
        notel=ttk.Label(left,textvariable=self.notes,wraplength=390,justify="left",style="Muted.TLabel");notel.pack(fill="x",pady=3,side="bottom",before=table)
        row=ttk.Frame(left);row.pack(fill="x",side="bottom",before=notel)
        for label,var in (("Начало",self.start),("Конец",self.end)):
            ttk.Label(row,text=label).pack(side="left");entry=ttk.Entry(row,textvariable=var,width=9);entry.pack(side="left",padx=(4,8));entry.bind("<Return>",lambda e:self.apply_field_bounds())
        self.button(row,"Сохранить",self.save_bounds).pack(side="right")
        manualrow=ttk.Frame(left);manualrow.pack(fill="x",pady=4,side="bottom",before=row);row=manualrow
        self.button(row,"Добавить вручную",self.add_manual).pack(side="left")
        self.button(row,"Удалить",self.delete_clip).pack(side="left",padx=5)
        self.button(row,"✓",lambda:self.rate_clip(1)).pack(side="right",padx=2)
        self.button(row,"✕",lambda:self.rate_clip(-1)).pack(side="right",padx=2)
        self.button(row,"★",self.favorite_clip).pack(side="right",padx=2)
        self.trim_panel=ttk.Frame(outer,style="Card.TFrame",padding=(9,5))
        top=ttk.Frame(self.trim_panel);top.pack(fill="x")
        ttk.Label(top,text="Монтаж",style="Header.TLabel").pack(side="left",padx=(0,8))
        ttk.Label(top,textvariable=self.trim_status,style="Muted.TLabel").pack(side="left")
        self.button(top,"↶",self.undo_edit).pack(side="left",padx=(10,2))
        self.button(top,"↷",self.redo_edit).pack(side="left",padx=2)
        self.button(top,"Разделить",self.split_at_cursor).pack(side="left",padx=2)
        self.button(top,"Объединить",lambda:self.choose_collection(True)).pack(side="left",padx=2)
        self.button(top,"Волны звука",self.request_waveforms).pack(side="left",padx=2)
        self.button(top,"Вернуть",self.revert_trim).pack(side="right",padx=1)
        self.button(top,"Весь матч",lambda:self.timeline.full()).pack(side="right",padx=1)
        self.button(top,"Фокус",lambda:self.timeline.focus()).pack(side="right",padx=1)
        self.timeline=TrimTimeline(self.trim_panel,self.timeline_changed,self.timeline_seek,lambda:bool(self.job or self.closing))
        self.timeline.pack(fill="x",pady=3)
        nudge_menu=ttk.Menubutton(top,text="Границы ▾");nudge_menu.pack(side="left",padx=3)
        nmenu=tk.Menu(nudge_menu,tearoff=False,bg=FIELD,fg=TEXT,activebackground=PURPLE)
        for text,edge,delta in (("Начало −5 с","start",-5),("Начало +5 с","start",5),("Конец −5 с","end",-5),("Конец +5 с","end",5)):
            nmenu.add_command(label=text,command=lambda e=edge,d=delta:self.nudge_trim(e,d))
        nudge_menu.configure(menu=nmenu)
        self.button(top,"−",lambda:self.timeline.zoom(1.7)).pack(side="right",padx=1)
        self.button(top,"+",lambda:self.timeline.zoom(.6)).pack(side="right",padx=1)
        preview_header=ttk.Frame(right);preview_header.pack(fill="x",pady=(0,7))
        ttk.Label(preview_header,text="Предпросмотр",style="Header.TLabel").pack(side="left")
        self.button(preview_header,"Субтитры",self.caption_dialog).pack(side="right",padx=3)
        self.button(preview_header,"Кадр 9:16",self.vertical_dialog).pack(side="right",padx=3)
        visuals=ttk.Menubutton(preview_header,text="Кадр ▾");visuals.pack(side="right",padx=3)
        visuals_menu=tk.Menu(visuals,tearoff=False,bg=FIELD,fg=TEXT,activebackground=PURPLE)
        visuals_menu.add_command(label="Слежение за объектом",command=lambda:self.target_dialog() if not self.job else None)
        visuals_menu.add_command(label="Экспорт обложки PNG",command=lambda:self.cover_dialog() if not self.job else None)
        visuals.configure(menu=visuals_menu)
        # Parent area stays flexible; only the aspect-ratio video surface is black.
        self.preview_host=tk.Frame(right,bg=PANEL,width=560,height=315)
        self.preview_host.pack(fill="both",expand=True)
        self.preview_host.pack_propagate(False)
        self.canvas=tk.Canvas(self.preview_host,bg="#08070c",highlightthickness=0,width=560,height=315)
        self.canvas.place(relx=.5,rely=.5,anchor="center",width=560,height=315)
        self.video_surface=tk.Frame(self.preview_host,bg="#08070c",highlightthickness=0)
        self.preview_host.bind("<Configure>",self.layout_preview)
        self.canvas.create_text(16,16,anchor="nw",fill=MUTED,text="Выберите момент для просмотра",tags="placeholder")
        self.canvas.bind("<ButtonPress-1>",self.drag_start);self.canvas.bind("<B1-Motion>",self.drag_move);self.canvas.bind("<ButtonRelease-1>",self.drag_end)
        self.canvas.bind("<Configure>",self.recenter_preview)
        seekrow=ttk.Frame(right);seekrow.pack(fill="x",pady=(7,3),side="bottom",before=self.preview_host)
        self.seek_slider=ttk.Scale(seekrow,from_=0,to=1,command=self.slider_changed);self.seek_slider.pack(side="left",fill="x",expand=True,padx=(0,7))
        self.seek_slider.bind("<ButtonPress-1>",self.scrub_press)
        self.seek_slider.bind("<B1-Motion>",self.scrub_move)
        self.seek_slider.bind("<ButtonRelease-1>",self.scrub_release)
        ttk.Checkbutton(seekrow,text="Вся запись",variable=self.full_preview,command=self.change_preview_range).pack(side="right",padx=4)
        ttk.Label(seekrow,textvariable=self.duration_text,style="Muted.TLabel").pack(side="right")
        row=ttk.Frame(right);row.pack(fill="x",pady=(4,3),side="bottom",before=seekrow)
        self.play_btn=self.button(row,"▶ Воспроизвести",self.play);self.play_btn.pack(side="left")
        self.button(row,"−5 с",lambda:self.skip(-5),action=False).pack(side="left",padx=(5,2))
        self.button(row,"+5 с",lambda:self.skip(5),action=False).pack(side="left",padx=2)
        self.button(row,"■",self.stop_player,action=False).pack(side="left",padx=2)
        at_entry=ttk.Entry(row,textvariable=self.at,width=9);at_entry.pack(side="left",padx=4);at_entry.bind("<Return>",lambda e:self.explicit_preview())
        self.button(row,"Кадр",self.explicit_preview).pack(side="left")
        self.button(row,"В окне",self.play_external).pack(side="right")
        ttk.Scale(row,from_=0,to=100,variable=self.volume,command=self.change_volume,length=64).pack(side="right",padx=5)
        row=ttk.Frame(outer);row.pack(fill="x",pady=(10,5),side="bottom",before=body)
        ttk.Label(row,textvariable=self.export_text,style="Header.TLabel").pack(side="left")
        ttk.Combobox(row,textvariable=self.layout,state="readonly",values=list(LAYOUTS),width=23).pack(side="left",padx=8)
        ttk.Checkbutton(row,text="NVENC",variable=self.nvenc).pack(side="left")
        self.button(row,"Папка",self.choose_output).pack(side="left",padx=5)
        self.button(row,"Открыть папку",self.open_output,action=False).pack(side="left",padx=4)
        self.button(row,"Все без откл.",lambda:self.export(True)).pack(side="right",padx=4)
        self.button(row,"Экспорт выбранного",lambda:self.export(False),accent=True).pack(side="right")
        progress=ttk.Frame(outer);progress.pack(fill="x",pady=(5,0),side="bottom",before=row)
        ttk.Label(progress,textvariable=self.progress_text,style="Muted.TLabel",width=15).pack(side="right",padx=(8,0))
        ttk.Progressbar(progress,variable=self.percent,maximum=1,length=160).pack(side="right")
        ttk.Label(progress,textvariable=self.status,style="Muted.TLabel",wraplength=800).pack(side="left",fill="x",expand=True)
        self.button(progress,"Журнал",self.show_log,action=False).pack(side="right",padx=8)
        self.root.bind("<Control-o>",lambda e:self.open() if not self.job else None)
        self.root.bind("<Escape>",lambda e:self.cancel() if self.job else self.stop_player())
        self.root.bind("<F5>",lambda e:self.analyze() if not self.job else None)
        def edit_key(e,fn):
            if isinstance(e.widget,(tk.Entry,ttk.Entry,tk.Text,ttk.Combobox)):return
            fn();return "break"
        self.root.bind("<Control-z>",lambda e:edit_key(e,self.undo_edit))
        self.root.bind("<Control-y>",lambda e:edit_key(e,self.redo_edit))
    def _prefs_writer(self):
        while not self.prefs_stop.is_set() or not self.prefs_queue.empty():
            try:payload=self.prefs_queue.get(timeout=.25)
            except queue.Empty:continue
            try:studio_prefs.save(payload)
            except (OSError,ValueError) as e:self.log("Настройки: "+str(e))
        self.prefs_done.set()
    def snapshot_prefs(self):
        self.prefs.update(output=self.output.get(),watch=self.watch_folder,mode=MODES.get(self.mode.get(),"ocr"),
                          layout=LAYOUTS.get(self.layout.get(),"fit"),nvenc=self.nvenc.get(),speech=self.speech.get(),subtitles=self.subtitles.get())
        payload=studio_prefs.validate(self.prefs)
        try:self.prefs_queue.get_nowait()
        except queue.Empty:pass
        try:self.prefs_queue.put_nowait(payload)
        except queue.Full:pass
    def apply_prefs(self,data):
        self.prefs=studio_prefs.validate(data);self.output.set(self.prefs["output"]);self.nvenc.set(self.prefs["nvenc"]);self.speech.set(self.prefs["speech"]);self.subtitles.set(self.prefs["subtitles"])
        self.mode.set(next((k for k,v in MODES.items() if v==self.prefs["mode"]),list(MODES)[1]))
        self.layout.set(next((k for k,v in LAYOUTS.items() if v==self.prefs["layout"]),next(iter(LAYOUTS))))
        self.watch_folder=self.prefs["watch"]
        if self.watch_folder:self.watch_generation+=1;self.watch_info.set("OBS: отслеживается "+self.watch_folder)
        self.status.set("Откройте завершённую запись OBS")
        from . import update_bundle
        if not self.prefs.get("update_feed"):self.prefs["update_feed"]=update_bundle.installed_channel()
        if self.prefs.get("auto_updates") and self.prefs.get("update_feed"):self.update_job=Job({"kind":"update_remote_check","feed":self.prefs["update_feed"]})
        elif self.prefs.get("auto_updates") and self.prefs.get("update_folder"):self.update_job=Job({"kind":"update_find","folder":self.prefs["update_folder"]})
    def apply_diagnostics(self,data):
        self.hardware=data
        gpu=data.get("gpu","").split(",")[0].strip()
        self.gpu_text.set(("NVENC • "+gpu[:28] if gpu else "NVENC доступен") if data.get("nvenc") else "CPU • резервный режим")
        if not data.get("ocr"):self.kda_text.set("OCR не установлен")
        self.log("Система: "+str(data))
    def settings_dialog(self):
        win=tk.Toplevel(self.root);win.title("Настройки PulseClip AI");win.configure(bg=PANEL);win.geometry("630x885");win.minsize(570,550);win.transient(self.root);win.grab_set()
        frame=ttk.Frame(win);frame.pack(fill="both",expand=True)
        canvas=tk.Canvas(frame,bg=PANEL,highlightthickness=0);canvas.pack(side="left",fill="both",expand=True)
        bar=ttk.Scrollbar(frame,orient="vertical",command=canvas.yview);bar.pack(side="right",fill="y")
        canvas.configure(yscrollcommand=bar.set)
        p=ttk.Frame(canvas,padding=18);window=canvas.create_window(0,0,anchor="nw",window=p)
        p.bind("<Configure>",lambda e:canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>",lambda e:canvas.itemconfigure(window,width=e.width))
        win.bind("<MouseWheel>",lambda e:canvas.yview_scroll(-max(-3,min(3,int(e.delta/120))),"units"))
        ttk.Label(p,text="Анализ и экспорт",style="Title.TLabel").pack(anchor="w",pady=(0,12))
        vars={}
        sensitivity_names={"strict":"Строгая","balanced":"Средняя","sensitive":"Высокая"}
        coverage_names={"fast":"Быстрый","balanced":"Баланс","deep":"Глубокий"}
        for key,label,values in (("before","Запас до убийства (сек)",[10,15,22,30,45,60]),("after","Запас после убийства (сек)",[10,18,25,30,45,60]),("merge_gap","Объединить убийства при паузе (сек)",[10,16,24,30,45]),("step","Шаг OCR (сек)",[.5,1.0,2.0]),("extra_limit","Доп. кандидатов в гибридном режиме",[0,3,5,8,12,20]),("quality","Качество кодирования",["fast","balanced","high"]),("speech_device","Устройство речи (опционально)",["cpu","cuda"]),("speech_model","Модель речи Whisper",["tiny","base","small","medium"]),("game_profile","Профиль игры (generic = без Dota HUD)",["dota","generic"]),("neural_device","Устройство аудиомодели",["auto","cpu","cuda"]),("neural_coverage","Глубина поиска AST (если установлен)",["fast","balanced","deep"]),("reaction_sensitivity","Чувствительность реакций",["strict","balanced","sensitive"]),("reaction_limit","Максимум отдельных голосовых клипов",[5,10,20,30,40,60])):
            line=ttk.Frame(p);line.pack(fill="x",pady=4);ttk.Label(line,text=label).pack(side="left")
            var=tk.StringVar(value=sensitivity_names[self.prefs[key]] if key=="reaction_sensitivity" else coverage_names[self.prefs[key]] if key=="neural_coverage" else str(self.prefs[key]));vars[key]=var
            ttk.Combobox(line,textvariable=var,values=[sensitivity_names[x] if key=="reaction_sensitivity" else coverage_names[x] if key=="neural_coverage" else str(x) for x in values],state="readonly",width=14).pack(side="right")
        gpu=tk.BooleanVar(value=self.prefs["gpu_decode"]);autowatch=tk.BooleanVar(value=self.prefs["auto_watch"]);learn=tk.BooleanVar(value=self.prefs["personalize"]);neural=tk.BooleanVar(value=self.prefs["neural_audio"])
        ttk.Checkbutton(p,text="Пробовать NVDEC при анализе (CPU fallback)",variable=gpu).pack(anchor="w",pady=5)
        ttk.Checkbutton(p,text="Автоанализ готовой записи OBS, если редактор свободен",variable=autowatch).pack(anchor="w",pady=5)
        ttk.Checkbutton(p,text="Добавлять доступные субтитры при экспорте",variable=self.subtitles).pack(anchor="w",pady=5)
        ttk.Checkbutton(p,text="Нейросеть звука (после установки модели AST)",variable=neural).pack(anchor="w",pady=5)
        ttk.Checkbutton(p,text="Учитывать мои оценки при ранжировании кандидатов",variable=learn).pack(anchor="w",pady=5)
        row=ttk.Frame(p);row.pack(fill="x")
        ttk.Button(row,text="Оценки ИИ",command=lambda:(win.destroy(),self.preference_dialog())).pack(side="left")
        ttk.Button(row,text="Обновление",command=lambda:(win.destroy(),self.update_dialog())).pack(side="left",padx=5)
        ttk.Button(row,text="Установить AST…",command=self.install_audio_model).pack(side="left",padx=5)
        ttk.Label(p,text="OCR 0,5 с — выше детализация; 2 с — быстрее. Для игр OBS 1080p60 рекомендуется 1 с.",wraplength=510,style="Muted.TLabel").pack(anchor="w",pady=6)
        ttk.Label(p,text="GPU: "+self.gpu_text.get()+"  •  OCR: "+("готов" if self.hardware.get("ocr") else "проверьте установку"),wraplength=510).pack(anchor="w",pady=6)
        def save():
            for k,v in vars.items():
                if k=="reaction_sensitivity":self.prefs[k]=next((key for key,label in sensitivity_names.items() if label==v.get()),"balanced")
                elif k=="neural_coverage":self.prefs[k]=next((key for key,label in coverage_names.items() if label==v.get()),"balanced")
                else:self.prefs[k]=float(v.get()) if k=="step" else v.get() if k in ("quality","speech_device","speech_model","game_profile","neural_device") else int(v.get())
            self.prefs["neural_audio"]=neural.get();self.prefs["gpu_decode"]=gpu.get();self.prefs["auto_watch"]=autowatch.get();self.prefs["personalize"]=learn.get();self.snapshot_prefs();win.destroy()
        ttk.Button(win,text="Сохранить настройки",command=save,style="Accent.TButton").pack(anchor="e",padx=18,pady=10)
    def install_audio_model(self):
        if os.name!="nt":
            messagebox.showinfo("AST","Установщик AST предназначен для Windows.");return
        root=Path(getattr(sys,"_MEIPASS",Path(__file__).resolve().parent.parent))
        script=root/"installer"/"install_audio_model.ps1"
        if not script.is_file():
            messagebox.showerror("AST","Файл установки AST отсутствует. Обновите PulseClip AI.");return
        if not messagebox.askyesno("Локальная аудиомодель","Установка бесплатна, но загрузит несколько ГБ зависимостей. Для RTX 50 выберите CUDA 12.8 в консоли. После установки включите AST в настройках. Продолжить?"):return
        try:
            system=Path(os.environ.get("SystemRoot",r"C:\Windows"))
            powershell=system/"System32"/"WindowsPowerShell"/"v1.0"/"powershell.exe"
            subprocess.Popen([str(powershell),"-NoProfile","-NoExit","-ExecutionPolicy","Bypass","-File",str(script)],creationflags=subprocess.CREATE_NEW_CONSOLE)
        except OSError as e:messagebox.showerror("AST",str(e))
    def gsi_dialog(self):
        from . import gsi, gsi_obs
        win=tk.Toplevel(self.root);win.title("Dota GSI • синхронизация OBS");win.geometry("640x500");win.configure(bg=PANEL);win.transient(self.root)
        panel=ttk.Frame(win,padding=18);panel.pack(fill="both",expand=True)
        ttk.Label(panel,text="Журнал игровых событий",style="Title.TLabel").pack(anchor="w")
        ttk.Label(panel,text="1. Сохраните конфиг в dota 2 beta/game/dota/cfg/gamestate_integration. В Steam добавьте -gamestateintegration и перезапустите Dota 2.\n2. В OBS: Инструменты → Настройки сервера WebSocket. Включите сервер, оставьте аутентификацию.\n3. Подключитесь до начала записи и матча. Не закрывайте PulseClip; не используйте паузу/разделение файла OBS.",wraplength=595,justify="left").pack(anchor="w",pady=12)
        def make_cfg():
            path=filedialog.asksaveasfilename(parent=win,initialfile="gamestate_integration_pulseclip.cfg",defaultextension=".cfg",filetypes=[("Dota GSI","*.cfg")])
            if not path:return
            if not Path(path).name.startswith("gamestate_integration_") or Path(path).suffix.lower()!=".cfg":messagebox.showerror("Конфиг","Сохраните файл gamestate_integration_pulseclip.cfg",parent=win);return
            try:
                token=gsi.local_token(storage.ROOT);Path(path).write_text(gsi.config(token),encoding="utf-8");messagebox.showinfo("Конфиг","Сохранено. Перезапустите Dota 2 после установки launch option.",parent=win)
            except (OSError,ValueError) as e:messagebox.showerror("Конфиг",str(e),parent=win)
        ttk.Button(panel,text="Сохранить конфиг Dota 2…",command=make_cfg).pack(anchor="w",pady=5)
        port=tk.StringVar(value="4455");password=tk.StringVar()
        for label,var,mask in (("Порт OBS",port,""),("Пароль OBS (не сохраняется)",password,"•")):
            row=ttk.Frame(panel);row.pack(fill="x",pady=5);ttk.Label(row,text=label).pack(side="left");ttk.Entry(row,textvariable=var,show=mask,width=25).pack(side="right")
        state=tk.StringVar(value="Не подключено");ttk.Label(panel,textvariable=state,wraplength=590,justify="left",style="Muted.TLabel").pack(anchor="w",pady=12)
        def connect():
            if self.gsi_bridge:messagebox.showinfo("GSI","Уже запущено. Сначала отключитесь.",parent=win);return
            try:
                n=int(port.get())
                if not 1<=n<=65535:raise ValueError("Порт")
                token=gsi.local_token(storage.ROOT);self.gsi_bridge=gsi_obs.Bridge(storage.ROOT,token,password.get(),n);password.set("")
            except (OSError,ValueError,AssertionError) as e:messagebox.showerror("GSI","Не удалось запустить локальный сервер. Проверьте порт и свободен ли порт GSI 53041.",parent=win)
        def disconnect():
            if self.gsi_bridge:self.gsi_bridge.close();self.gsi_bridge=None
        row=ttk.Frame(panel);row.pack(fill="x");ttk.Button(row,text="Подключить",command=connect,style="Accent.TButton").pack(side="left");ttk.Button(row,text="Отключить",command=disconnect).pack(side="left",padx=8)
        ttk.Label(panel,text="Полный журнал используется вместо OCR автоматически. Частичный — только в режиме «Журнал Dota GSI / OBS». Видео, пароль и игровые идентификаторы не передаются наружу.",wraplength=595,style="Muted.TLabel").pack(anchor="w",pady=12)
        def refresh():
            if not win.winfo_exists():return
            if self.gsi_bridge:
                d=self.gsi_bridge.status();state.set(f"OBS: {'подключён' if d['obs'] else 'ожидание'}  •  Dota: {'матч' if d['match'] else 'сигнал' if d['gsi'] else 'ожидание'}\nКадров журнала: {d['samples']}  •  Сохранено записей: {d['saved']}\n{d['note']}")
            else:state.set("Не подключено")
            win.after(500,refresh)
        refresh()
    def open_output(self):
        folder=self.output.get()
        def work():
            try:
                Path(folder).mkdir(parents=True,exist_ok=True)
                if os.name=="nt":os.startfile(folder)
                else:subprocess.Popen(["xdg-open",folder])
            except OSError as e:self.log(str(e))
        threading.Thread(target=work,daemon=True).start()
    def obs_list(self):
        if self.job:return
        def show(history):
            win=tk.Toplevel(self.root);win.title("Очередь OBS");win.geometry("850x470");win.configure(bg=PANEL)
            records=list(dict.fromkeys(self.ready_obs+[r["path"] for r in history]))
            status={r["path"]:r for r in history}
            box=tk.Listbox(win,bg=FIELD,fg=TEXT,selectbackground=PURPLE,selectmode="extended");box.pack(fill="both",expand=True,padx=12,pady=12)
            labels={"queued":"В очереди","running":"Прервано / повторить","done":"Готово","empty":"Нет моментов","failed":"Ошибка","cancelled":"Отменено"}
            def fill():
                box.delete(0,"end")
                for path in records:
                    r=status.get(path,{})
                    box.insert("end",f"{labels.get(r.get('state'),'Новая')} • {r.get('count',0)} клипов • {path}")
            fill()
            bar=ttk.Frame(win,padding=8);bar.pack(fill="x")
            def add():
                for path in filedialog.askopenfilenames(parent=win,filetypes=[("Видео OBS","*.mkv *.mp4 *.mov *.webm *.avi")]):
                    if path not in records:records.append(path)
                fill()
            def chosen():
                sel=box.curselection()
                if sel:win.destroy();self.load(records[sel[0]])
            def analyze(all_items=False):
                selected=records if all_items else [records[i] for i in box.curselection()]
                if selected:
                    win.destroy();self.run_batch(selected)
            def detail():
                sel=box.curselection()
                if sel:messagebox.showinfo("Очередь",status.get(records[sel[0]],{}).get("note") or "Нет дополнительных сведений",parent=win)
            ttk.Button(bar,text="Добавить файлы",command=add).pack(side="left")
            ttk.Button(bar,text="Открыть",command=chosen).pack(side="left",padx=4)
            ttk.Button(bar,text="Сведения",command=detail).pack(side="left")
            ttk.Button(bar,text="Анализ всех",command=lambda:analyze(True)).pack(side="right")
            ttk.Button(bar,text="Анализ выбранных",style="Accent.TButton",command=analyze).pack(side="right",padx=5)
            ttk.Label(win,text="Выберите несколько завершённых записей. Анализ использует текущие настройки; результат открывается из истории.",wraplength=790).pack(padx=10,pady=8)
            box.bind("<Double-1>",lambda e:chosen())
        self.start_job({"kind":"batch_rows"},show)
    def run_batch(self,paths):
        if self.trim_originals:self.status.set("Сохраните изменения перед запуском очереди");return
        self.snapshot_prefs()
        def done(data):
            ok={r["path"] for r in data["rows"] if r["state"] in ("done","empty")}
            self.ready_obs=[p for p in self.ready_obs if str(Path(p).resolve()) not in ok]
            self.status.set(f"Очередь: {data['finished']}/{data['total']} обработано • {data['clips']} клипов • результаты в истории")
        self.start_job({"kind":"batch","paths":paths,"prefs":self.prefs},done)
    def mixer_dialog(self):
        win=tk.Toplevel(self.root);win.title("Микшер • игра и микрофон");win.geometry("490x370");win.configure(bg=PANEL)
        frame=ttk.Frame(win,padding=18);frame.pack(fill="both",expand=True)
        vars={}
        for key,label in (("game_gain","Громкость игры, %"),("mic_gain","Громкость микрофона, %")):
            ttk.Label(frame,text=label).pack(anchor="w");v=tk.IntVar(value=self.prefs[key]);vars[key]=v
            line=ttk.Frame(frame);line.pack(fill="x",pady=4)
            ttk.Scale(line,from_=0,to=200,variable=v).pack(side="left",fill="x",expand=True)
            ttk.Label(line,textvariable=v,width=5).pack(side="right")
        profile=tk.StringVar(value=self.prefs["audio_profile"]);fade=tk.BooleanVar(value=self.prefs["fade"])
        ttk.Label(frame,text="Обработка микрофона: off / speech / duck").pack(anchor="w",pady=(12,3))
        ttk.Combobox(frame,values=["off","speech","duck"],textvariable=profile,state="readonly").pack(fill="x")
        ttk.Checkbutton(frame,text="Плавные края клипов при экспорте",variable=fade).pack(anchor="w",pady=8)
        ttk.Label(frame,text="Duck: приглушает игровой звук, пока звучит микрофон. Микс-прокси создаётся только для выбранного клипа.",wraplength=435,style="Muted.TLabel").pack(anchor="w")
        def save(play=False):
            self.prefs.update(game_gain=vars["game_gain"].get(),mic_gain=vars["mic_gain"].get(),audio_profile=profile.get(),fade=fade.get())
            self.mix_proxy=None;self.snapshot_prefs();win.destroy()
            if play:self.preview_mix()
        ttk.Button(frame,text="Сохранить",command=save).pack(side="left",pady=12)
        ttk.Button(frame,text="Прослушать микс",style="Accent.TButton",command=lambda:save(True)).pack(side="right",pady=12)
    def preview_mix(self):
        if self.job or not self.media:return
        if self.selected() is None:self.status.set("Выберите клип для микса");return
        try:
            a,b=self.bounds();at=max(a,min(b-.1,self.safe_at()))
            signature=(self.identity,a,b,self.track(self.game.get()),self.track(self.mic.get()))
            def ready(data):
                self.mix_proxy=(signature,data["path"]);self.full_preview.set(False);self.update_seek_range()
                self.at.set(f"{at:.2f}");self.set_slider(at);self.play()
            self.start_job(self.payload("mix_preview",start=a,end=b,game=signature[3],mic=signature[4],prefs=self.prefs),ready)
        except ValueError as e:self.status.set(str(e))
    def _diagnostics(self):
        # Independent thread observes event-loop stalls even if Tk is stuck.
        file=storage.ROOT/"studio.log"
        last=0
        while not self._watchdog_stop.is_set():
            try:
                file.parent.mkdir(parents=True,exist_ok=True)
                if file.exists() and file.stat().st_size>2*1024*1024:
                    file.replace(file.with_suffix(".old.log"))
                lines=[]
                while len(lines)<100:
                    try:lines.append(self.logq.get_nowait())
                    except queue.Empty:break
                lag=time.monotonic()-self.heartbeat
                if lag>2 and time.monotonic()-last>8:
                    last=time.monotonic();lines.append(f"UI watchdog: пауза цикла {lag:.2f} с (в том числе системные диалоги)")
                if lines:
                    with file.open("a",encoding="utf-8") as f:
                        for line in lines:f.write(time.strftime("%Y-%m-%d %H:%M:%S")+" "+str(line)+"\n")
            except OSError:pass
            self._watchdog_stop.wait(.5)
    def log(self,s):self.logq.put(str(s))
    def show_log(self):
        path=storage.ROOT/"studio.log"
        def work():
            try:
                if os.name=="nt":os.startfile(str(path))
                else:subprocess.Popen(["xdg-open",str(path)])
            except OSError as e:self.log(str(e))
        threading.Thread(target=work,daemon=True).start()
    def set_busy(self,yes):
        for b in self.actions:b.state(["disabled"] if yes else ["!disabled"])
        self.cancel_btn.state(["!disabled"] if yes else ["disabled"])
    def payload(self,kind,**extra):
        if not self.media:raise ValueError("Откройте запись")
        return {"kind":kind,"media":asdict(self.media),"identity":self.identity,**extra}
    def start_job(self,payload,done,failed=None):
        if self.job or self.closing:return False
        self.cancel_preview();self.stop_player()
        self.percent.set(0);self.progress_text.set("0%");self.job_started=time.monotonic();self.set_busy(True);self.done=done;self.failed=failed;self.job=Job(payload);return True
    def cancel(self):
        if self.job:self.job.cancel();self.status.set("Отмена… процесс освобождает файлы")
    def open(self):
        p=filedialog.askopenfilename(filetypes=[("Видео OBS","*.mkv *.mp4 *.mov *.webm *.avi"),("Все файлы","*.*")])
        if p:self.load(p)
    def load(self,p):
        if self.trim_originals:
            self.status.set("Сохраните монтаж перед открытием другой записи");return
        self.status.set("Чтение записи и истории…")
        self.start_job({"kind":"load","path":p},self.loaded)
    def loaded(self,data):
        self.mix_proxy=None;self.kda_gaps=[];self.fresh_kda=False;self.media=core.Media(**data["media"]);self.identity=data["identity"];self.undo_stack.clear();self.draft_undo.clear();self.draft_redo.clear();self.timeline.set_waveforms(5,[]);self.trim_originals.clear();self.edit_index=None;self.timeline.clear();self.trim_panel.pack_forget();self.trim_status.set("Выберите клип")
        self.profile_roi=self.prefs["roi_profiles"].get(f"{self.media.width}x{self.media.height}")
        self.roi=None;self.roi_mode=False;self.photo=None;self.photo_full=None;self.photo_small=None;self.canvas_image=None;self.canvas.delete("all")
        self.canvas.create_text(16,16,anchor="nw",fill=MUTED,text="Загрузка кадра…")
        self.roi_info.set("Профиль K/D/A • будет проверен" if self.profile_roi else "Автопоиск")
        self.match=None;self.match_info.set("Не выбран")
        if MODES[self.mode.get()]=="match":self.mode.set(list(MODES)[1])
        self.src.set(f"{Path(self.media.path).name}   •   {self.media.width}×{self.media.height}   •   {stamp(self.media.duration)}   •   {self.media.fps:.0f} FPS")
        names=["Нет"]+[f"{i+1}: {t['title']}" for i,t in enumerate(self.media.audio)]
        for box,var,key in ((self.game_box,self.game,"game"),(self.mic_box,self.mic,"mic")):
            box.configure(values=names);i=data["roles"].get(key);var.set(names[i+1] if i is not None else names[0])
        self.clips=[core.Clip(**c) for c in data["clips"]];self.refresh()
        self.start.set("0");self.end.set(f"{min(60,self.media.duration):.2f}");self.at.set("0");self.full_preview.set(False);self.seek_slider.configure(from_=0,to=self.media.duration);self.set_slider(0);self.duration_text.set("00:00 / "+stamp(self.media.duration));self.kda_text.set("Ожидает анализа")
        self.status.set("Запись открыта • история загружена" if self.clips else "Запись открыта • нажмите «Найти моменты»")
        self.preview_cache.clear();self.layout_preview()
        self.notes.set("Сохранённые фрагменты" if self.clips else "Для точного поиска выделите видимую строку K/D/A или используйте журнал матча.")
        self.schedule_preview(0)
    def history(self):
        def done(rows):
            win=tk.Toplevel(self.root);win.title("История записей");win.geometry("660x360");win.configure(bg=BG)
            box=tk.Listbox(win,bg=FIELD,fg=TEXT,selectbackground=PURPLE,selectmode="extended");box.pack(fill="both",expand=True,padx=12,pady=12)
            for x in rows:box.insert("end",x["path"])
            def open_selected():
                sel=box.curselection()
                if sel:win.destroy();self.load(rows[sel[0]]["path"])
            box.bind("<Double-1>",lambda e:open_selected())
            row=ttk.Frame(win,padding=(10,0));row.pack(fill="x",pady=(0,10))
            ttk.Button(row,text="Открыть",command=open_selected).pack(side="left")
            def collect():
                sels=box.curselection()
                if not sels or self.job:return
                if self.trim_originals:self.status.set("Сохраните границы перед сборкой");return
                paths=[rows[i]["path"] for i in sels];win.destroy()
                self.start_job({"kind":"compilation_collect","paths":paths},self.compilation_dialog)
            ttk.Button(row,text="Собрать из выбранных записей",command=collect,style="Accent.TButton").pack(side="right")
            self.status.set("История загружена")
        self.start_job({"kind":"history"},done)
    def import_match(self):
        if not self.media:messagebox.showinfo("Матч","Сначала откройте запись.");return
        choice=messagebox.askyesnocancel("Источник","Да — локальный JSON матча; Нет — публичный Match ID (запрос к OpenDota). Видео не передаётся.")
        if choice is None:return
        if choice:
            p=filedialog.askopenfilename(filetypes=[("JSON","*.json")])
            if not p:return
            job={"kind":"match","file":p}
        else:
            mid=simpledialog.askstring("OpenDota","Публичный Match ID")
            if not mid:return
            job={"kind":"match","match_id":mid}
        self.start_job(job,self.match_dialog)
    def match_dialog(self,data):
        win=tk.Toplevel(self.root);win.title("Выберите своего игрока");win.geometry("620x460");win.configure(bg=PANEL)
        ttk.Label(win,text="Выберите себя и укажите секунду записи, соответствующую 0:00 матча.",wraplength=580).pack(padx=12,pady=12)
        ttk.Label(win,text="Например, если матч начался через 130 секунд видео, смещение = 130. Паузы требуют поправки.",wraplength=580,style="Muted.TLabel").pack(padx=12)
        box=tk.Listbox(win,bg=FIELD,fg=TEXT,selectbackground=PURPLE);box.pack(fill="both",expand=True,padx=12,pady=10)
        for i,p in enumerate(data["players"]):
            box.insert("end",f"{i+1}. {p['name']}  |  герой №{p['hero']}  |  аккаунт {p['account']}  |  kills {p['kills']}")
        ttk.Label(win,text="Введите смещение или «авто» для синхронизации по ≥3 убийствам OCR.",wraplength=570,style="Muted.TLabel").pack(pady=4)
        off=tk.StringVar(value="авто");ttk.Entry(win,textvariable=off).pack(pady=5)
        def confirm():
            try:
                i=box.curselection()[0];offset=None if off.get().strip().casefold() in ("авто","auto") else parse_time(off.get())
                if not isinstance(data["players"][i].get("kills_log"),list):raise ValueError("Нет журнала убийств этого игрока")
                self.match=(data,i,offset);self.match_info.set("Выбран игрок "+str(i+1));self.mode.set(list(MODES)[2]);win.destroy()
                self.status.set("Матч импортирован • проверьте смещение и запустите анализ")
            except (IndexError,ValueError) as e:messagebox.showerror("Матч",str(e) or "Выберите игрока",parent=win)
        ttk.Button(win,text="Использовать убийства игрока",command=confirm).pack(pady=8)
    @staticmethod
    def track(v):
        return None if v=="Нет" else int(v.split(":")[0])-1
    def analyze(self):
        if not self.media:messagebox.showinfo("Анализ","Сначала откройте запись.");return
        mode=MODES[self.mode.get()]
        if self.trim_originals:
            self.status.set("Сохраните монтаж перед новым анализом");return
        self.snapshot_prefs()
        job=self.payload("analyze",mode=mode,roi=self.roi,profile_roi=self.profile_roi,game=self.track(self.game.get()),mic=self.track(self.mic.get()),speech=self.speech.get(),device=self.prefs["speech_device"],prefs=self.prefs,gpu_decode=self.prefs["gpu_decode"],check_time=self.safe_at(),fresh_kda=getattr(self,"fresh_kda",False))
        if mode=="match":
            if not self.match:messagebox.showinfo("Матч","Импортируйте журнал матча.");return
            job.update(match=self.match[0],player=self.match[1],offset=self.match[2])
        self.status.set("Подготовка анализа…")
        if self.start_job(job,self.analyzed):
            self.fresh_kda=False;self.kda_gaps=[]
            self.analysis_had_previous=self.analysis_had_previous or bool(self.clips)
            self.clips=[];self.edit_index=None;self.timeline.clear();self.trim_panel.pack_forget();self.refresh();self.start.set("0");self.end.set("0")
            self.notes.set("Новый анализ выполняется. Старые клипы остаются в истории записи.")
    def analyzed(self,result):
        raw_gaps=result.get("stats",{}).get("unlocalized",[])
        self.kda_gaps=playerkills.review_intervals(raw_gaps,self.media.duration) if raw_gaps and self.media else []
        if result["roi"]:
            self.roi=result["roi"];self.roi_info.set("K/D/A: проверьте рамку")
        if result.get("stats"):
            st=result["stats"];rate=st["readable"]/max(1,st["frames"]);self.kda_text.set(f"K/D/A • {rate:.0%} кадров • {st.get('decoder','OCR')}")
            if result.get("roi") and rate>=.80 and st["readable"]>=3 and st.get("resets",0)==0:
                self.profile_roi=list(result["roi"]);self.prefs["roi_profiles"][f"{self.media.width}x{self.media.height}"]=self.profile_roi;self.snapshot_prefs()
                self.roi_info.set("K/D/A: профиль сохранён")
        elif result["source"]:self.kda_text.set(result["source"][:48])
        had_previous=self.analysis_had_previous or bool(self.clips)
        self.analysis_had_previous=False
        self.clips=[core.Clip(**c) for c in result["clips"]];getattr(self,"undo_stack",UndoStack()).clear();getattr(self,"draft_undo",[]).clear();getattr(self,"draft_redo",[]).clear();self.edit_index=None;self.trim_originals.clear();self.refresh()
        if self.clips:
            self.tree.selection_set("0");self.select()
        else:
            self.start.set("0");self.end.set("0");self.update_seek_range()
        kills=sum(c.score_details.get("player_kills",0) for c in self.clips if not c.score_details.get("preserved_edit"))
        candidates=sum(not c.score_details.get("player_kills") and not c.score_details.get("preserved_edit") for c in self.clips)
        self.status.set(f"Клипов: {len(self.clips)} • убийств по источнику: {kills} • кандидатов: {candidates} • {result['source']}")
        reviews=result.get("review_stats",{})
        if reviews.get("restored") or reviews.get("preserved"):
            self.status.set(self.status.get()+f" • перенесено: {reviews.get('restored',0)} • отдельно: {reviews.get('preserved',0)}")
        note=result.get("note")
        if note:self.notes.set(note+("\nСтарые клипы скрыты, но сохранены в истории." if not result["clips"] and had_previous else ""))
        elif not self.clips:self.notes.set("Новых моментов не найдено.")
        self.log(self.status.get()+" "+(note or ""))
    def kda_gap_dialog(self):
        if not self.media or self.job:return
        rows=list(getattr(self,"kda_gaps",[]))
        if not rows:
            messagebox.showinfo("K/D/A","После последнего анализа нет неуточнённых интервалов. Это не гарантия, что все убийства распознаны.");return
        win=tk.Toplevel(self.root);win.title("K/D/A • интервалы на проверку");win.geometry("640x410");win.transient(self.root);win.grab_set()
        panel=ttk.Frame(win,padding=16);panel.pack(fill="both",expand=True)
        ttk.Label(panel,text="Проверьте плохо читаемые участки",style="Title.TLabel").pack(anchor="w")
        ttk.Label(panel,text="Счётчик вырос между кадрами, но точное время неизвестно. Эти интервалы не считаются подтверждёнными убийствами.",wraplength=595).pack(anchor="w",pady=8)
        grid=ttk.Frame(panel);grid.pack(fill="both",expand=True)
        table=ttk.Treeview(grid,columns=("span","len","number"),show="headings",selectmode="browse",height=8)
        for key,label,width in (("span","Время записи",200),("len","Длительность",120),("number","Возможный прирост",160)):
            table.heading(key,text=label);table.column(key,width=width,anchor="center")
        table.pack(side="left",fill="both",expand=True)
        scroll=ttk.Scrollbar(grid,orient="vertical",command=table.yview);scroll.pack(side="right",fill="y");table.configure(yscrollcommand=scroll.set)
        for i,r in enumerate(rows):table.insert("","end",iid=str(i),values=(f"{stamp(r['start'])}–{stamp(r['end'])}",f"{r['end']-r['start']:.1f} с",f"+{r['count']} K?"))
        table.selection_set("0")
        def chosen():
            sel=table.selection()
            return rows[int(sel[0])] if sel else None
        def jump(edge):
            r=chosen()
            if r is None:return
            win.destroy();self.stop_player();self.full_preview.set(True);self.update_seek_range();self.seek_to(r[edge],native=False)
        def draft():
            r=chosen()
            if r is None:return
            if self.trim_originals:
                messagebox.showinfo("Монтаж","Сначала сохраните текущий монтаж.",parent=win);return
            try:c=playerkills.review_clip(r,self.media.duration)
            except ValueError as e:messagebox.showinfo("Интервал",str(e),parent=win);return
            if self.save_list(self.clips+[c],len(self.clips)):win.destroy()
        bar=ttk.Frame(panel);bar.pack(fill="x",pady=(10,0))
        ttk.Button(bar,text="К началу",command=lambda:jump("start")).pack(side="left")
        ttk.Button(bar,text="К концу",command=lambda:jump("end")).pack(side="left",padx=5)
        ttk.Button(bar,text="Создать черновик",style="Accent.TButton",command=draft).pack(side="right")
        table.bind("<Double-1>",lambda e:jump("start"))
    def refresh(self):
        self.tree.delete(*self.tree.get_children())
        for i,c in enumerate(self.clips):
            tag="approved" if c.rating==1 else "rejected" if c.rating==-1 else "kill" if c.score_details.get("player_kills") else "candidate"
            label=(f"{c.score_details['player_kills']} K • "+("Журнал" if c.score_details.get("source")=="Журнал матча" else "K/D/A")) if c.score_details.get("player_kills") and not c.score_details.get("preserved_edit") else c.category
            if c.score_details.get("merged_manually") and c.score_details.get("player_kills"):label=f"{c.score_details['player_kills']} K • вручную"
            if c.score_details.get("kill_group"):label+=" • серия"
            if c.score_details.get("has_combat_candidate"):label+=" + драка"
            if c.score_details.get("player_assists") and not c.score_details.get("preserved_edit"):label+=f" +{c.score_details['player_assists']} A"
            if c.score_details.get("has_voice_reaction"):label+=" + реакция"
            if c.score_details.get("has_hp_candidate"):label+=" + HP"
            if c.favorite:label="★ "+label
            if c.rating==1:label="✓ "+label
            elif c.rating==-1:label="✕ "+label
            self.tree.insert("","end",iid=str(i),values=(f"{stamp(c.start)}–{stamp(c.end)}",f"{c.end-c.start:.1f} с",c.score,label),tags=(tag,"odd" if i%2 else "even"))
        kills=sum(c.score_details.get("player_kills",0) for c in self.clips if not c.score_details.get("preserved_edit"))
        self.stats_text.set(f"{len(self.clips)} клипов  /  {kills} K")
    def sort_tree(self,col):
        key={"span":lambda c:c.start,"len":lambda c:c.end-c.start,"score":lambda c:c.score,"kind":lambda c:c.category}[col]
        reverse=self.sort_reverse.get(col,col=="score");self.sort_reverse[col]=not reverse
        for pos,i in enumerate(sorted(range(len(self.clips)),key=lambda i:key(self.clips[i]),reverse=reverse)):self.tree.move(str(i),"",pos)
    def review_menu(self,event):
        if self.job:return
        row=self.tree.identify_row(event.y)
        if not row:return
        self.tree.selection_set(row)
        menu=tk.Menu(self.root,tearoff=False,bg=FIELD,fg=TEXT,activebackground=PURPLE)
        menu.add_command(label="Одобрить",command=lambda:self.rate_clip(1));menu.add_command(label="Отклонить",command=lambda:self.rate_clip(-1));menu.add_command(label="Снять оценку",command=lambda:self.rate_clip(0));menu.add_command(label="Переключить избранное",command=self.favorite_clip)
        try:menu.tk_popup(event.x_root,event.y_root)
        finally:menu.grab_release()
    def rate_clip(self,rating):
        i=self.selected()
        if i is not None and not self.job:
            new=list(self.clips);new[i]=replace(new[i],rating=rating);self.save_list(new,i)
    def favorite_clip(self):
        i=self.selected()
        if i is not None and not self.job:
            new=list(self.clips);new[i]=replace(new[i],favorite=not new[i].favorite);self.save_list(new,i)
    def selected(self):
        rows=self.tree.selection()
        return int(rows[0]) if rows else None
    def select(self,event=None):
        i=self.selected()
        if i is None or i>=len(self.clips):return
        if event is not None and self.edit_index==i:return
        if self.edit_index is not None and self.edit_index!=i and not self.job:
            # Commit valid typed fields to the in-memory draft before switching.
            try:self.apply_field_bounds(index=self.edit_index,quiet=True)
            except ValueError:pass
        self.stop_player();self.edit_index=i;c=self.clips[i];self.start.set(f"{c.start:.2f}");self.end.set(f"{c.end:.2f}")
        self.notes.set(" • ".join(c.reasons[:6])[:850])
        t=c.start;self.at.set(f"{t:.2f}");self.update_seek_range();self.set_slider(t);self.schedule_preview(t)
        self.sync_trim(focus=True)
    def toggle_trim(self):
        self.trim_visible=not self.trim_visible
        if self.trim_visible:self.sync_trim(focus=True)
        else:self.trim_panel.pack_forget()
    def sync_trim(self,focus=False):
        i=self.selected()
        if i is None or i>=len(self.clips) or not self.media:
            self.timeline.clear();self.trim_panel.pack_forget();return
        c=self.clips[i]
        self.timeline.set_clip(self.media.duration,c.start,c.end,c.score_details.get("times",[]),self.safe_at(),focus=focus)
        if self.trim_visible and not self.trim_panel.winfo_manager():self.trim_panel.pack(fill="x",side="bottom",before=self.body,pady=(5,4))
        self.trim_status.set(f"{c.end-c.start:.1f} с"+(" • не сохранено" if i in self.trim_originals else " • сохранено"))
    def edit_bounds(self,i,a,b,*,seek_edge=None):
        if self.job or not self.media or i is None or not 0<=i<len(self.clips):return
        core.validate_clip(self.media,a,b)
        c=self.clips[i]
        if abs(a-c.start)<.001 and abs(b-c.end)<.001:return
        self.draft_undo.append(self.draft_snapshot());self.draft_undo=self.draft_undo[-20:];self.draft_redo.clear()
        if i not in self.trim_originals:self.trim_originals[i]=c
        self.clips[i]=replace(c,start=a,end=b,bounds_edited=True)
        original=self.trim_originals[i]
        if abs(a-original.start)<.001 and abs(b-original.end)<.001:
            self.clips[i]=replace(self.clips[i],bounds_edited=original.bounds_edited);self.trim_originals.pop(i)
        if self.tree.exists(str(i)):
            vals=list(self.tree.item(str(i),"values"));vals[:2]=[f"{stamp(a)}–{stamp(b)}",f"{b-a:.1f} с"];self.tree.item(str(i),values=vals)
        if self.selected()==i:
            self.start.set(f"{a:.2f}");self.end.set(f"{b:.2f}");self.update_seek_range();self.sync_trim()
            if seek_edge:self.timeline_seek(a if seek_edge=="start" else max(a,b-.04))
        self.status.set("Границы изменены • нажмите «Сохранить» для записи в историю")
    def apply_field_bounds(self,index=None,quiet=False):
        i=self.selected() if index is None else index
        if i is None or self.job:return
        try:a,b=self.bounds();self.edit_bounds(i,a,b)
        except ValueError as e:
            if quiet:raise
            messagebox.showerror("Границы",str(e))
    def timeline_changed(self,a,b,edge):
        self.stop_player();self.edit_bounds(self.selected(),a,b,seek_edge=edge)
    def timeline_seek(self,t):
        a,b=self.preview_range()
        if t<a or t>b:
            self.stop_player();self.full_preview.set(True);self.update_seek_range()
        self.seek_to(t)
    def nudge_trim(self,edge,delta):
        if self.job or not self.timeline.model:return
        m=self.timeline.model
        value=(m.start if edge=="start" else m.end)+delta
        a,b=m.move(edge,value);self.timeline_changed(a,b,edge)
    def revert_trim(self):
        i=self.selected()
        if i not in self.trim_originals or self.job:return
        old=self.trim_originals[i];self.edit_bounds(i,old.start,old.end);self.status.set("Исходные границы восстановлены")
    def bounds(self):
        if not self.media:raise ValueError("Откройте запись")
        a,b=parse_time(self.start.get()),parse_time(self.end.get());core.validate_clip(self.media,a,b);return a,b
    def save_list(self,new,selected=None,after=None,record=True):
        if self.job or not self.media:return False
        previous=self.committed_snapshot();old_index=self.selected();cursor=self.safe_at()
        job=self.payload("save",clips=[asdict(c) for c in new])
        def done(_):
            if record and previous!=new:self.undo_stack.push(previous)
            self.clips=new;self.trim_originals.clear();self.draft_undo.clear();self.draft_redo.clear();self.edit_index=None;self.refresh()
            if selected is not None and 0<=selected<len(new):
                self.tree.selection_set(str(selected));self.select()
                if selected==old_index and new[selected].start<=cursor<new[selected].end:self.seek_to(cursor,native=False)
            else:self.update_seek_range()
            self.status.set("Изменения сохранены");self.sync_trim(focus=True)
            if after:after()
        return self.start_job(job,done)
    def save_bounds(self):
        try:
            i=self.selected()
            if i is None:raise ValueError("Выберите клип")
            a,b=self.bounds();self.edit_bounds(i,a,b);self.save_list(list(self.clips),i)
        except ValueError as e:messagebox.showerror("Границы",str(e))
    def add_manual(self):
        try:
            a,b=self.bounds();self.save_list(self.clips+[core.Clip(a,b,0,["Ручная нарезка"],manual=True,category="Вручную")],len(self.clips))
        except ValueError as e:messagebox.showerror("Границы",str(e))
    def delete_clip(self):
        i=self.selected()
        if i is not None:self.save_list([c for j,c in enumerate(self.clips) if i!=j])
    def preview_range(self):
        if not self.media:return (0.,1.)
        if not self.full_preview.get() and self.selected() is not None:
            try:return self.bounds()
            except ValueError:pass
        return 0.,self.media.duration
    def update_seek_range(self):
        a,b=self.preview_range();self.slider_lock=True
        try:self.seek_slider.configure(from_=a,to=b)
        finally:self.slider_lock=False
    def change_preview_range(self):
        self.stop_player();self.update_seek_range();self.seek_to(self.safe_at(),native=False)
    def set_slider(self,t):
        self.slider_lock=True
        try:self.seek_slider.set(t)
        finally:self.slider_lock=False
        if self.media:
            a,b=self.preview_range()
            self.duration_text.set(stamp(max(0,t-a))+" / "+stamp(b-a) + (" • "+stamp(t) if a else ""))
        if hasattr(self,"timeline"):self.timeline.set_playhead(t)
    def seek_to(self,t,native=True):
        if not self.media or self.job or not math.isfinite(t):return
        a,b=self.preview_range();t=max(a,min(max(a,b-.05),float(t)))
        self.at.set(f"{t:.2f}");self.set_slider(t)
        if native and self.embedded and not self.embedded.done.is_set() and not self.embedded.stop_event.is_set():
            self.embedded.seek(t)
        else:self.schedule_preview(t)
    def skip(self,delta):self.seek_to(self.safe_at()+delta)
    def slider_changed(self,value):
        if not self.slider_lock:self.seek_to(float(value))
    def scrub_press(self,e):
        self.scrubbing=True;self.scrub_move(e);return "break"
    def scrub_move(self,e):
        if self.media and not self.job:
            a,b=self.preview_range()
            # Direct click-to-position; avoid Tk's default small step on the trough.
            width=max(1,self.seek_slider.winfo_width()-16)
            t=a+(b-a)*max(0.,min(1.,(e.x-8)/width))
            t=max(a,min(max(a,b-.05),t));self.at.set(f"{t:.2f}");self.set_slider(t)
            if not self.embedded or self.embedded.done.is_set():self.schedule_preview(t)
        return "break"
    def scrub_release(self,e):
        self.scrub_move(e);self.scrubbing=False;self.seek_to(self.safe_at());return "break"
    def schedule_preview(self,t):
        if not self.media or self.job or self.closing or (self.embedded and not self.embedded.done.is_set()):return
        if self.preview_after:self.root.after_cancel(self.preview_after)
        self.preview_after=self.root.after(260,lambda:self.request_preview(t))
    def cancel_preview(self):
        self.preview_serial+=1
        if self.preview_after:self.root.after_cancel(self.preview_after);self.preview_after=None
        if self.preview_job:self.preview_job.cancel()
    def request_preview(self,t):
        self.preview_after=None
        if self.job or self.closing or not self.media or (self.embedded and not self.embedded.done.is_set()):return
        self.cancel_preview()
        width=max(1,self.canvas.winfo_width());height=max(1,self.canvas.winfo_height())
        if width<65 or height<40:return
        width=min(1600,width);height=min(900,height)
        key=(tuple(self.identity),round(float(t),2),width,height)
        cached=self.preview_cache.get(key)
        if cached is not None:
            self.current_preview=t
            self.show_preview(cached.decode("ascii"));return
        # At most one preview worker, wait asynchronously for prior cancellation.
        if self.preview_job and not self.preview_job.finished.is_set():
            self.preview_after=self.root.after(120,lambda:self.request_preview(t));return
        self.preview_key=key;self.preview_job=Job(self.payload("preview",time=t,width=width,height=height));self.current_preview=t
    def explicit_preview(self):
        try:self.seek_to(parse_time(self.at.get()))
        except ValueError as e:messagebox.showerror("Кадр",str(e))
    def show_preview(self,data):
        self.photo_full=tk.PhotoImage(data=data);self.photo_small=self.photo_full.subsample(2,2);self.photo=self.photo_full
        self.canvas.delete("all");self.canvas_image=self.canvas.create_image(0,0,anchor="nw",image=self.photo)
        self.recenter_preview()
        if self.roi_mode:self.canvas.create_text(8,8,anchor="nw",fill="#fff",text="Выделите только цифры K/D/A",tags="prompt")
    def recenter_preview(self,event=None):
        if not self.photo or self.canvas_image is None:return
        cw,ch=self.canvas.winfo_width(),self.canvas.winfo_height()
        wanted=self.photo_full if self.photo_full.width()<=cw*1.35 and self.photo_full.height()<=ch*1.35 else self.photo_small
        if wanted is not self.photo:
            self.photo=wanted;self.canvas.itemconfigure(self.canvas_image,image=self.photo)
        x=(cw-self.photo.width())//2;y=(ch-self.photo.height())//2
        self.image_origin=(x,y);self.canvas.coords(self.canvas_image,x,y)
        if self.roi:self.draw_roi(self.roi)
    def layout_preview(self,event=None):
        """Only resize geometry on Configure; a snapshot refresh is debounced."""
        if self.closing:return
        w=self.preview_host.winfo_width();h=self.preview_host.winfo_height()
        if event is not None:w,h=event.width,event.height
        if w<10 or h<10:return
        sw,sh=(self.media.width,self.media.height) if self.media else (1920,1080)
        box=fit_box(w,h,sw,sh)
        if box==self.preview_box:return
        self.preview_box=box
        self.canvas.place_configure(width=box[0],height=box[1])
        if self.embedded and not self.embedded.done.is_set():
            self.video_surface.place_configure(width=box[0],height=box[1])
            return
        if self.resize_after:self.root.after_cancel(self.resize_after)
        self.resize_after=self.root.after(380,self.resize_preview_done)
    def resize_preview_done(self):
        self.resize_after=None
        if self.media and not self.job and not self.closing and not self.embedded:
            # One decode after the user stops resizing, never on every resize event.
            self.schedule_preview(self.current_preview if self.current_preview is not None else self.safe_at())
    def draw_roi(self,roi):
        if not self.photo:return
        self.canvas.delete("roi")
        x,y,w,h=roi;pw,ph=self.photo.width(),self.photo.height()
        ox,oy=self.image_origin
        self.canvas.create_rectangle(ox+x*pw,oy+y*ph,ox+(x+w)*pw,oy+(y+h)*ph,outline="#c69aff",width=2,tags="roi")
    def calibrate(self):
        if not self.media:messagebox.showinfo("K/D/A","Сначала откройте запись.");return
        try:t=parse_time(self.at.get())
        except ValueError:t=0
        self.status.set("Загружаем крупный кадр для точной калибровки…")
        self.calibration_time=t
        self.start_job(self.payload("preview",time=t,calibration=True),self.calibration_window)
    def calibration_window(self,data):
        win=tk.Toplevel(self.root);win.title("Калибровка K/D/A — выделите три числа");win.configure(bg=BG);win.transient(self.root);win.grab_set()
        photo=tk.PhotoImage(data=data);win.photo=photo;pw,ph=photo.width(),photo.height()
        ttk.Label(win,text="Обведите ТОЛЬКО три числа У/С/П (например 5/2/7). Если таблица раскрыта, выбирайте текущие цифры, не целевой столбец, не всю таблицу.",wraplength=pw).pack(padx=10,pady=8)
        canvas=tk.Canvas(win,width=pw,height=ph,bg="#08070c",highlightthickness=0);canvas.pack(padx=10)
        canvas.create_image(0,0,image=photo,anchor="nw");state={"start":None,"roi":None}
        if self.roi:
            x,y,w,h=self.roi;canvas.create_rectangle(x*pw,y*ph,(x+w)*pw,(y+h)*ph,outline="#ba87ff",width=2,tags="roi")
        label=ttk.Label(win,text="Выберите область");label.pack(pady=6)
        remember=tk.BooleanVar(value=True);ttk.Checkbutton(win,text="Запомнить область для записей того же разрешения (проверять OCR)",variable=remember).pack(pady=4)
        def press(e):state["start"]=(e.x,e.y)
        def move(e):
            if state["start"]:
                canvas.delete("roi");canvas.create_rectangle(*state["start"],e.x,e.y,outline="#ba87ff",width=2,tags="roi")
        def release(e):
            if not state["start"]:return
            x,y=state["start"];state["start"]=None;l,r=sorted((max(0,min(pw,x)),max(0,min(pw,e.x))));t,b=sorted((max(0,min(ph,y)),max(0,min(ph,e.y))))
            try:state["roi"]=playerkills.validate_roi((l/pw,t/ph,(r-l)/pw,(b-t)/ph));label.configure(text="Область выбрана")
            except ValueError as ex:state["roi"]=None;label.configure(text=str(ex))
        def confirm():
            if not state["roi"]:return
            self.roi=state["roi"];self.roi_info.set("K/D/A: проверяем");self.draw_roi(self.roi)
            save_profile=remember.get();win.destroy()
            self.check_kda(at=getattr(self,"calibration_time",self.safe_at()),remember=save_profile)
        canvas.bind("<ButtonPress-1>",press);canvas.bind("<B1-Motion>",move);canvas.bind("<ButtonRelease-1>",release)
        ttk.Button(win,text="Сохранить область",style="Accent.TButton",command=confirm).pack(pady=8)
        self.status.set("Калибровка K/D/A")
    def safe_at(self):
        try:return parse_time(self.at.get())
        except (ValueError,TypeError):return 0.
    def auto_kda(self):
        if not self.media:
            messagebox.showinfo("K/D/A","Сначала откройте запись и переместитесь на кадр матча.");return
        self.status.set("Автопоиск K/D/A по кадрам матча…")
        self.start_job(self.payload("kda_check",roi=None,time=self.safe_at(),quick=False),lambda result:self.checked_kda(result,True))
    def check_kda(self,at=None,remember=False):
        if not self.media:
            messagebox.showinfo("K/D/A","Сначала откройте запись.");return
        t=self.safe_at() if at is None else at
        self.status.set("Быстрая проверка K/D/A…")
        self.start_job(self.payload("kda_check",roi=self.roi or self.profile_roi,time=t,quick=True),
                       lambda result:self.checked_kda(result,remember))
    def checked_kda(self,result,remember=False):
        if result.get("roi") and result.get("ok"):
            self.roi=result["roi"];self.draw_roi(self.roi)
        samples=result.get("samples",[])
        readings=[f"{stamp(row['time'])}: "+("/".join(map(str,row["value"])) if row["value"] is not None else "не прочитано") for row in samples]
        value=next((row["value"] for row in samples if row["value"] is not None),None)
        if result["ok"] and value is not None:
            current="/".join(map(str,value))
            self.roi_info.set("OCR: "+current)
            self.status.set("OCR прочитал "+current+" • сверьте цифры с кадром")
            self.kda_text.set("Проверка: "+current)
            if remember and self.roi:
                self.profile_roi=list(self.roi)
                self.prefs["roi_profiles"][f"{self.media.width}x{self.media.height}"]=list(self.roi)
                self.snapshot_prefs()
        else:
            self.roi_info.set("OCR не читает область")
            self.kda_text.set("K/D/A не прочитан")
            self.status.set("OCR не прошёл проверку • выделите только три числа")
        self.notes.set(result["note"]+("\n"+"; ".join(readings) if readings else ""))
        self.log(self.status.get()+" "+result["note"])
    def diagnostic_clip(self):
        if not self.media:
            messagebox.showinfo("Тестовый отрывок","Откройте запись и выберите момент рядом с убийством.");return
        dest=filedialog.asksaveasfilename(title="Сохранить диагностические 30 секунд (только видео, без микрофона и звука)",defaultextension=".mkv",filetypes=[("Видео MKV","*.mkv")],initialfile="PulseClip_diagnostic.mkv")
        if not dest:return
        def done(data):
            self.status.set(f"Тестовый отрывок сохранён • {data['size']/1024**2:.1f} МБ")
            messagebox.showinfo("Готово","Видео без звука сохранено локально. Если хотите, прикрепите его в чат для проверки распознавания.\n"+data["path"])
        self.start_job(self.payload("diagnostic_clip",dest=dest,time=self.safe_at()),done)
    def recompute_kda(self):
        if not self.media or self.job:return
        if MODES[self.mode.get()] not in ("auto","ocr","hybrid","voice_hybrid","smart"):
            self.mode.set(next(k for k,v in MODES.items() if v=="ocr"))
        self.fresh_kda=True;self.analyze()
    def reset_roi(self):
        self.fresh_kda=True;self.roi=None;self.profile_roi=None;self.roi_mode=False;self.canvas.delete("roi");self.roi_info.set("Автопоиск")
        if self.media:self.prefs["roi_profiles"].pop(f"{self.media.width}x{self.media.height}",None);self.snapshot_prefs()
    def drag_start(self,e):
        if self.roi_mode and self.photo:self.drag=(e.x,e.y)
    def drag_move(self,e):
        if not self.drag:return
        self.canvas.delete("roi");self.canvas.create_rectangle(*self.drag,e.x,e.y,outline="#c69aff",width=2,tags="roi")
    def drag_end(self,e):
        if not self.drag or not self.photo:return
        x,y=self.drag;self.drag=None;pw,ph=self.photo.width(),self.photo.height();ox,oy=self.image_origin
        l,r=sorted((max(0,min(pw,x-ox)),max(0,min(pw,e.x-ox))));t,b=sorted((max(0,min(ph,y-oy)),max(0,min(ph,e.y-oy))))
        try:self.roi=playerkills.validate_roi((l/pw,t/ph,(r-l)/pw,(b-t)/ph))
        except ValueError as ex:self.status.set(str(ex));return
        self.roi_mode=False;self.roi_info.set("K/D/A: выделено вручную");self.draw_roi(self.roi)
        self.status.set("Область задана • нажмите «Проверить»")
    def stop_player(self):
        self.play_after_stop=False;self.player_generation+=1
        if self.embedded and not self.embedded.done.is_set():
            self.embedded.stop();self.playback_stopping=time.monotonic()
        p=self.player;self.player=None
        if p and p.poll() is None:
            threading.Thread(target=lambda: self._terminate(p),daemon=True).start()
    @staticmethod
    def _terminate(p):
        try:p.terminate();p.wait(timeout=3)
        except (OSError,subprocess.TimeoutExpired):
            try:p.kill()
            except OSError:pass
    def change_volume(self,value):
        if self.embedded and not self.embedded.done.is_set():self.embedded.set_volume(float(value))
    def play(self):
        if self.job or not self.media:return
        if self.embedded and not self.embedded.done.is_set():
            if self.embedded.stop_event.is_set():self.play_after_stop=True;self.status.set("Открываем выбранную позицию…");return
            paused=self.embedded.toggle()
            self.play_btn.configure(text="▶ Продолжить" if paused else "Ⅱ Пауза")
            return
        a,b=self.preview_range()
        at=self.safe_at()
        if not math.isfinite(at) or at<a or at>=b-.10:at=a
        self.at.set(f"{at:.2f}");self.set_slider(at)
        self.stop_player();self.cancel_preview()
        box=self.preview_box or fit_box(self.preview_host.winfo_width(),self.preview_host.winfo_height(),self.media.width,self.media.height)
        self.video_surface.place(relx=.5,rely=.5,anchor="center",width=box[0],height=box[1]);self.video_surface.lift()
        self.playback_error=False;self.status.set("Открываем встроенный проигрыватель…");self.play_btn.configure(text="Ⅱ Пауза")
        source=self.media.path;offset=0
        signature=(self.identity,a,b,self.track(self.game.get()),self.track(self.mic.get()))
        if self.mix_proxy and self.mix_proxy[0]==signature and Path(self.mix_proxy[1]).is_file():
            source=self.mix_proxy[1];offset=a
        self.embedded=EmbeddedSession(self.video_surface.winfo_id(),source,a,b,position=at,volume=self.volume.get(),offset=offset)
    def play_external(self):
        if self.job or not self.media:return
        a,b=self.preview_range()
        at=self.safe_at()
        if not math.isfinite(at) or at<a or at>=b-.10:at=a
        self.at.set(f"{at:.2f}");self.set_slider(at)
        self.stop_player();self.cancel_preview()
        source=self.media.path;offset=0
        signature=(self.identity,a,b,self.track(self.game.get()),self.track(self.mic.get()))
        if self.mix_proxy and self.mix_proxy[0]==signature and Path(self.mix_proxy[1]).is_file():
            source=self.mix_proxy[1];offset=a
        gen=self.player_generation;self.status.set("Воспроизведение в отдельном окне")
        # Process creation is also off the GUI thread.
        def launch():
            try:
                args=[core.binary("ffplay"),"-loglevel","error","-nostats","-autoexit","-threads","2","-vf","scale=1280:-2","-ss",str(at-offset),"-t",str(b-at),"-window_title","PulseClip • Preview",source]
                p=core.spawn(args,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                if self.closing or gen!=self.player_generation:self._terminate(p)
                else:self.watch_notify.put(("player",(gen,p)))
            except Exception as e:self.watch_notify.put(("error",str(e)))
        threading.Thread(target=launch,daemon=True).start()
    def choose_output(self):
        p=filedialog.askdirectory()
        if p:self.output.set(p);self.snapshot_prefs();self.status.set("Экспорт: "+p)
    def export(self,all_clips):
        try:
            if all_clips:
                if self.selected() is not None:self.apply_field_bounds(quiet=True)
                rows=[c for c in self.clips if c.rating!=-1]
            else:
                i=self.selected()
                if i is None:raise ValueError("Выберите клип")
                a,b=self.bounds();rows=[replace(self.clips[i],start=a,end=b)]
            if not rows:raise ValueError("Нет фрагментов")
            self.start_job(self.payload("export",clips=[asdict(c) for c in rows],folder=self.output.get(),**self.export_options()),lambda rows:self.status.set(f"Экспорт завершён: {len(rows)} • {self.output.get()}"))
        except ValueError as e:messagebox.showerror("Экспорт",str(e))
    def choose_watch(self):
        p=filedialog.askdirectory()
        if p:self.watch_generation+=1;self.watch_folder=p;self.ready_obs=[];self.auto_attempted.clear();self.watch_info.set("OBS: отслеживается "+p);self.snapshot_prefs()
    def _watch_loop(self):
        watcher=storage.Watcher(settle=45);generation=-1
        while not self.watch_stop.is_set():
            folder=self.watch_folder;g=self.watch_generation
            if generation!=g:generation=g;watcher=storage.Watcher(settle=45)
            if folder:
                try:
                    for p in watcher.scan(folder):
                        watcher.mark(p)
                        if storage.stored(p) is None:self.watch_notify.put(("obs",(g,p)))
                except Exception as e:self.log("OBS monitor: "+str(e))
            self.watch_stop.wait(4)
    def poll(self):
        if self.closed:return
        self.heartbeat=time.monotonic()
        try:
            if self.update_job:
                try:
                    e=self.update_job.events.get_nowait()
                    if e["kind"] in ("done","error","cancel"):
                        if e["kind"]=="done" and e["data"]:
                            self.update_hint.set("Обновление "+str(e["data"]["version"] if isinstance(e["data"],dict) else e["data"][2]));self.update_badge.pack(side="right",padx=3)
                        if e["kind"]=="error":self.log("Обновление: "+str(e["data"]))
                        self.update_job=None
                except queue.Empty:pass
            if self.diag_job:
                try:
                    e=self.diag_job.events.get_nowait()
                    if e["kind"]=="done":self.apply_diagnostics(e["data"]);self.diag_job=None
                    elif e["kind"] in ("error","cancel"):self.gpu_text.set("Проверка недоступна");self.log(e["data"]);self.diag_job=None
                except queue.Empty:pass
            if self.job:
                progress=self.job.progress()
                if progress:self.percent.set(max(0,min(1,progress[0])));self.status.set(progress[1])
                elapsed=time.monotonic()-self.job_started
                self.progress_text.set(f"{self.percent.get():.0%}  •  {stamp(elapsed)}")
                for _ in range(20):
                    try:event=self.job.events.get_nowait()
                    except queue.Empty:break
                    kind,data=event["kind"],event["data"]
                    if kind=="log":self.log(data);continue
                    operation=self.job.payload.get("kind");callback=self.done;failure=self.failed;self.job=None;self.done=None;self.failed=None;self.set_busy(False)
                    if kind=="done" and not self.closing:self.percent.set(1);self.progress_text.set("100%");callback(data)
                    elif kind=="error":
                        self.status.set("Ошибка: "+str(data)[:160]);self.log(data)
                        if operation=="analyze" and not self.closing:
                            self.notes.set("Повторите поиск той же записи. Доступный промежуточный кэш K/D/A будет проверен перед повторным OCR. Старые клипы остаются в истории.")
                        if failure and not self.closing:failure(str(data))
                    elif kind=="cancel":
                        self.status.set("Анализ остановлен • можно повторить" if operation=="analyze" else "Операция отменена")
                        if operation=="analyze" and not self.closing:
                            self.notes.set("Нажмите «Найти моменты» снова. Если промежуточные кадры K/D/A сохранены, программа проверит и использует их. Старые клипы остаются в истории.")
                        if failure and not self.closing:failure("Операция отменена")
                    break
            if self.preview_job:
                for _ in range(4):
                    try:event=self.preview_job.events.get_nowait()
                    except queue.Empty:break
                    if event["kind"]=="done" and not self.preview_job.cancelled.is_set() and not self.closing:
                        self.preview_cache.put(self.preview_key,event["data"].encode("ascii"));self.show_preview(event["data"])
                    elif event["kind"]=="error" and not self.preview_job.cancelled.is_set():self.log(event["data"])
                if self.preview_job.finished.is_set() and self.preview_job.events.empty():self.preview_job=None
            if self.embedded:
                session=self.embedded
                for _ in range(16):
                    try:typ,val=session.events.get_nowait()
                    except queue.Empty:break
                    if typ=="started":self.status.set("Воспроизведение внутри приложения")
                    elif typ=="time" and not session.stop_event.is_set() and not self.scrubbing:
                        seq,at=val
                        if seq==session.seek_id:self.at.set(f"{at:.2f}");self.set_slider(at)
                    elif typ=="error":
                        self.playback_error=True;self.status.set("Встроенный плеер: "+str(val)+" • доступно «В окне»");self.log(val)
                    elif typ=="done":
                        self.video_surface.place_forget();self.play_btn.configure(text="▶ Воспроизвести")
                        self.embedded=None;self.playback_stopping=0.
                        if not self.job and not self.closing:
                            if self.play_after_stop:
                                self.play_after_stop=False;self.root.after_idle(self.play);break
                            if not self.playback_error:
                                if not session.stop_event.is_set():self.at.set(f"{session.end:.2f}");self.set_slider(session.end)
                                self.status.set("Воспроизведение остановлено" if session.stop_event.is_set() else "Фрагмент просмотрен")
                            self.schedule_preview(self.safe_at())
                        break
            for _ in range(4):
                try:kind,data=self.watch_notify.get_nowait()
                except queue.Empty:break
                if kind=="obs" and data[0]==self.watch_generation:
                    # Do not silently replace the currently reviewed source.
                    if data[1] not in self.ready_obs:self.ready_obs.append(data[1])
                    self.watch_info.set(f"OBS • готовых записей: {len(self.ready_obs)}")
                elif kind=="player":
                    gen,p=data
                    if self.closing or gen!=self.player_generation:threading.Thread(target=self._terminate,args=(p,),daemon=True).start()
                    else:self.player=p
                elif kind=="error":self.status.set(data);self.log(data)
            # Process newly finalized OBS recordings once the editor is free.
            # Do not open a different file while the user is editing or reviewing.
            if self.prefs["auto_watch"] and not self.media and not self.job and not self.closing and not any(isinstance(w,tk.Toplevel) for w in self.root.winfo_children()):
                pending=[p for p in self.ready_obs if p not in self.auto_attempted]
                if pending:
                    self.auto_attempted.update(pending);self.run_batch(pending)
        except Exception as e:self.log(traceback.format_exc());self.status.set("Ошибка интерфейса: "+str(e))
        if self.closing and not self.job and not self.preview_job and (not self.embedded or self.embedded.done.is_set() or (self.playback_stopping and time.monotonic()-self.playback_stopping>5)):
            self.prefs_stop.set()
            if self.prefs_done.is_set():
                self.closed=True;self._watchdog_stop.set();self.root.destroy();return
        self.root.after(70,self.poll)
    def close(self):
        if self.closing:return
        if self.trim_originals:
            if self.job:self.status.set("Дождитесь текущей операции, чтобы сохранить монтаж");return
            self.save_list(list(self.clips),self.selected(),after=self.close);return
        self.snapshot_prefs();self.closing=True;self.watch_stop.set();
        if self.gsi_bridge:self.gsi_bridge.close();self.gsi_bridge=None
        self.cancel_preview();self.stop_player()
        if self.resize_after:self.root.after_cancel(self.resize_after);self.resize_after=None
        if self.diag_job:self.diag_job.cancel()
        if self.update_job:self.update_job.cancel()
        if self.job:self.cancel()
        self.status.set("Закрытие • освобождаем рабочие процессы…");self.set_busy(True)

def main():
    # Normal Tk window manager, no forced synchronous Win32 redraw.
    root=tk.Tk();Studio(root);root.mainloop()
if __name__=="__main__":main()
