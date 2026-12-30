"""Studio dialogs and operations. Media-heavy work goes through Studio worker."""
from __future__ import annotations
import tkinter as tk
from tkinter import ttk,messagebox,filedialog
from dataclasses import replace,asdict
from pathlib import Path
from copy import deepcopy
import os,math
from . import core,studio_pro,clipedit,framing,editing,__version__
from .review import UndoStack

class StudioTools:
    def committed_snapshot(self):
        rows=list(self.clips)
        for i,c in self.trim_originals.items():
            if i<len(rows):rows[i]=c
        return deepcopy(rows)
    def draft_snapshot(self):
        # Clips are replaced, not mutated, during trim; snapshots use isolated copies.
        return deepcopy(self.clips),deepcopy(self.trim_originals),self.selected(),self.safe_at()
    def restore_draft(self,snapshot):
        self.clips,self.trim_originals,i,t=snapshot;self.edit_index=None;self.refresh()
        if i is not None and 0<=i<len(self.clips):
            self.tree.selection_set(str(i));self.select();self.seek_to(t,native=False)
        self.sync_trim()
    def undo_edit(self):
        if self.job or not self.media:return
        if self.draft_undo:
            self.draft_redo.append(self.draft_snapshot());self.restore_draft(self.draft_undo.pop());self.status.set("Отменено изменение границы");return
        if self.trim_originals:
            self.clips=self.committed_snapshot();self.trim_originals.clear()
            i=self.selected();self.edit_index=None;self.refresh()
            if i is not None and i<len(self.clips):self.tree.selection_set(str(i));self.select()
            self.status.set("Несохранённые изменения границ отменены");return
        if not self.undo_stack.items:self.status.set("Нет действий для отмены");return
        current=deepcopy(self.clips);target=deepcopy(self.undo_stack.items[-1])
        self.save_list(target,min(self.selected() or 0,len(target)-1) if target else None,after=lambda:self.undo_stack.undo(current),record=False)
    def redo_edit(self):
        if self.job or not self.media:return
        if self.draft_redo:
            self.draft_undo.append(self.draft_snapshot());self.restore_draft(self.draft_redo.pop());self.status.set("Повторено изменение границы");return
        if self.trim_originals:self.status.set("Сохраните или отмените текущие границы");return
        if not self.undo_stack.future:self.status.set("Нет действий для повтора");return
        current=deepcopy(self.clips);target=deepcopy(self.undo_stack.future[-1])
        self.save_list(target,min(self.selected() or 0,len(target)-1) if target else None,after=lambda:self.undo_stack.redo(current),record=False)
    def selected_clip(self):
        if self.job or not self.media:return None
        i=self.selected()
        if i is None or i>=len(self.clips):self.status.set("Выберите клип");return None
        try:self.apply_field_bounds(quiet=True)
        except ValueError as e:messagebox.showerror("Границы",str(e));return None
        return i,self.clips[i]
    def split_at_cursor(self):
        chosen=self.selected_clip()
        if chosen is None:return
        i,c=chosen
        try:
            a,b=studio_pro.split_clip(c,self.safe_at())
            self.save_list(self.clips[:i]+[a,b]+self.clips[i+1:],i+1)
        except ValueError as e:messagebox.showinfo("Разделить",str(e))
    def choose_collection(self,merge=False):
        if not self.media or self.job or not self.clips:return
        if self.selected() is not None and self.selected_clip() is None:return
        win=tk.Toplevel(self.root);win.title("Объединить границы" if merge else "Собрать один ролик")
        win.geometry("670x480");win.transient(self.root);win.grab_set()
        p=ttk.Frame(win,padding=16);p.pack(fill="both",expand=True)
        ttk.Label(p,text="Выберите фрагменты" if merge else "Монтаж • порядок частей",style="Title.TLabel").pack(anchor="w",pady=(0,8))
        ttk.Label(p,text="Объединяются только перекрывающиеся или соседние отрезки." if merge else "Части склеиваются без пауз между ними. Выберите порядок и экспортируйте MP4.",wraplength=620,style="Muted.TLabel").pack(anchor="w")
        tree=ttk.Treeview(p,columns=("time","len","event"),show="headings",selectmode="extended",height=8)
        for c,h,w in (("time","Время записи",155),("len","Длина",90),("event","Момент",350)):
            tree.heading(c,text=h);tree.column(c,width=w,stretch=c=="event")
        sc=ttk.Scrollbar(p,orient="vertical",command=tree.yview);tree.configure(yscrollcommand=sc.set)
        sc.pack(side="right",fill="y");tree.pack(fill="both",expand=True,pady=8)
        def fmt(t):return f"{int(t)//60:02d}:{int(t)%60:02d}"
        for i,c in sorted(enumerate(self.clips),key=lambda q:q[1].start):
            tree.insert("","end",iid=str(i),values=(f"{fmt(c.start)} — {fmt(c.end)}",f"{c.end-c.start:.1f} с",c.category))
            if not merge and c.rating!=-1:tree.selection_add(str(i))
        if merge and self.selected() is not None:tree.selection_add(str(self.selected()))
        text=tk.StringVar()
        def selected():return [int(i) for i in tree.get_children() if i in tree.selection()]
        def update(*_):
            rows=selected();text.set(f"Выбрано: {len(rows)} • {sum(self.clips[i].end-self.clips[i].start for i in rows):.1f} с")
        tree.bind("<<TreeviewSelect>>",update);update()
        ttk.Label(p,textvariable=text,style="Muted.TLabel").pack(anchor="w")
        row=ttk.Frame(p);row.pack(fill="x",pady=(6,0))
        def move(delta):
            hit=tree.selection()
            if len(hit)!=1:return
            item=hit[0];tree.move(item,"",max(0,min(len(tree.get_children())-1,tree.index(item)+delta)))
        if not merge:
            ttk.Button(row,text="↑ Выше",command=lambda:move(-1)).pack(side="left")
            ttk.Button(row,text="↓ Ниже",command=lambda:move(1)).pack(side="left",padx=4)
            ttk.Button(row,text="Выбрать все без откл.",command=lambda:tree.selection_set(tuple(str(i) for i,c in enumerate(self.clips) if c.rating!=-1))).pack(side="left")
        def finish():
            ids=selected()
            try:
                if not ids:raise ValueError("Выберите клипы")
                if merge:
                    c=studio_pro.merge_touching([self.clips[i] for i in ids]);n=min(ids);rows=[p for j,p in enumerate(self.clips) if j not in ids];rows.insert(n,c)
                    win.destroy();self.save_list(rows,n)
                else:
                    # Explicit ordered selection; accidental overlaps are rejected.
                    ordered=sorted((self.clips[i].start,self.clips[i].end) for i in ids)
                    if any(b>c+.001 for (a,b),(c,d) in zip(ordered,ordered[1:])):raise ValueError("Клипы перекрываются. Объедините их границы или снимите лишний выбор.")
                    dest=filedialog.asksaveasfilename(parent=win,initialdir=self.output.get(),initialfile="PulseClip_montage.mp4",defaultextension=".mp4",filetypes=[("MP4","*.mp4")])
                    if not dest:return
                    if Path(dest).exists():raise ValueError("Выберите новое имя файла; существующий ролик не перезаписывается.")
                    clips=[asdict(self.clips[i]) for i in ids];win.destroy()
                    self.start_job(self.payload("montage",clips=clips,dest=dest,folder=self.output.get(),**self.export_options()),lambda x:self.status.set("Монтаж сохранён: "+x["path"]))
            except ValueError as e:messagebox.showinfo("Монтаж",str(e),parent=win)
        ttk.Button(row,text="Объединить" if merge else "Экспорт монтажа",style="Accent.TButton",command=finish).pack(side="right")
    def compilation_dialog(self,data):
        items=data["items"]
        if not items:self.status.set("Нет доступных клипов в выбранных записях");return
        win=tk.Toplevel(self.root);win.title("Сборка из нескольких матчей");win.geometry("825x580");win.transient(self.root);win.grab_set()
        p=ttk.Frame(win,padding=15);p.pack(fill="both",expand=True)
        ttk.Label(p,text="Сборка из нескольких матчей",style="Title.TLabel").pack(anchor="w")
        ttk.Label(p,text="Выберите клипы или автоподбор. Порядок в таблице — порядок в итоговом вертикальном ролике.",wraplength=760,style="Muted.TLabel").pack(anchor="w",pady=6)
        if data.get("missing"):ttk.Label(p,text=f"Недоступных записей: {len(data['missing'])}",style="Muted.TLabel").pack(anchor="w")
        tree=ttk.Treeview(p,columns=("source","time","length","score","event"),show="headings",selectmode="extended",height=10)
        for k,title,w in (("source","Запись",185),("time","Начало",75),("length","Длина",75),("score","Баллы",65),("event","Момент",260)):
            tree.heading(k,text=title);tree.column(k,width=w,stretch=k in ("source","event"))
        sc=ttk.Scrollbar(p,orient="vertical",command=tree.yview);tree.configure(yscrollcommand=sc.set)
        sc.pack(side="right",fill="y");tree.pack(fill="both",expand=True,pady=5)
        for n,item in enumerate(items):
            c=item["clip"];tree.insert("","end",iid=str(n),values=(Path(item["source"]).name,f"{int(c['start'])//60:02d}:{int(c['start'])%60:02d}",f"{c['end']-c['start']:.1f} с",c["score"],c["category"]))
        msg=tk.StringVar()
        def chosen():return [int(i) for i in tree.get_children() if i in tree.selection()]
        def update(*_):
            ids=chosen();msg.set(f"Выбрано: {len(ids)}  •  {sum(items[i]['clip']['end']-items[i]['clip']['start'] for i in ids):.1f} с")
        tree.bind("<<TreeviewSelect>>",update);update()
        ttk.Label(p,textvariable=msg).pack(anchor="w")
        row=ttk.Frame(p);row.pack(fill="x",pady=5)
        budget=tk.StringVar(value="60")
        ttk.Label(row,text="Лимит автоподбора, сек").pack(side="left")
        ttk.Combobox(row,textvariable=budget,values=["30","60","90","120","180"],width=7,state="readonly").pack(side="left",padx=4)
        def plan():
            if self.job:return
            def ready(result):
                if not win.winfo_exists():return
                tree.selection_set(tuple(str(x) for x in result["selected"]))
                for pos,i in enumerate(result["selected"]):tree.move(str(i),"",pos)
                update()
            self.start_job({"kind":"compilation_plan","items":items,"budget":float(budget.get()),"order":"hook"},ready,lambda error:msg.set(error[:180]) if win.winfo_exists() else None)
        ttk.Button(row,text="Автоподбор",command=plan).pack(side="left",padx=4)
        ttk.Button(row,text="Выбрать все",command=lambda:tree.selection_set(tree.get_children())).pack(side="left")
        def move(delta):
            if self.job:return
            ids=tree.selection()
            if len(ids)!=1:return
            tree.move(ids[0],"",max(0,min(len(items)-1,tree.index(ids[0])+delta)))
        ttk.Button(row,text="↑",command=lambda:move(-1)).pack(side="left",padx=2)
        ttk.Button(row,text="↓",command=lambda:move(1)).pack(side="left",padx=2)
        def render():
            if self.job:return
            order=chosen()
            if not order:msg.set("Выберите фрагменты или нажмите автоподбор");return
            dest=filedialog.asksaveasfilename(parent=win,initialdir=self.output.get(),initialfile="PulseClip_best_matches.mp4",defaultextension=".mp4",filetypes=[("MP4","*.mp4")])
            if not dest:return
            if Path(dest).exists():msg.set("Выберите новое имя");return
            win.destroy();self.start_job({"kind":"compilation_render","items":[items[i] for i in order],"dest":dest,**self.export_options()},
                lambda result:self.status.set("Сборка сохранена: "+result["path"]))
        ttk.Button(row,text="Экспорт сборки",command=render,style="Accent.TButton").pack(side="right")
    def request_waveforms(self):
        if self.job or not self.media:return
        game,mic=self.track(self.game.get()),self.track(self.mic.get())
        if game is None and mic is None:self.status.set("Выберите звуковую дорожку");return
        def ready(data):
            self.timeline.set_waveforms(data["hz"],[(label,data["tracks"].get(str(t),[])) for label,t in (("Игра",game),("Микрофон",mic)) if t is not None])
            self.status.set("Звуковые дорожки готовы");self.schedule_preview(self.safe_at())
        self.start_job(self.payload("waveform",game=game,mic=mic),ready)
    def export_options(self):
        # Keep all paths in the worker; no encoding on GUI.
        return dict(layout=self.layout_id(),nvenc=self.nvenc.get(),game=self.track(self.game.get()),
                    mic=self.track(self.mic.get()),subtitles=self.subtitles.get(),quality=self.prefs["quality"],prefs=self.prefs)
    def caption_dialog(self):
        chosen=self.selected_clip()
        if chosen is None:return
        i,clip=chosen
        win=tk.Toplevel(self.root);win.title("Субтитры клипа");win.geometry("690x560");win.transient(self.root);win.grab_set()
        p=ttk.Frame(win,padding=16);p.pack(fill="both",expand=True)
        ttk.Label(p,text="Субтитры • "+f"{clip.end-clip.start:.1f} с",style="Title.TLabel").pack(anchor="w")
        ttk.Label(p,text="Строки: начало | конец | текст. Время относительно начала клипа, в секундах.",style="Muted.TLabel",wraplength=635).pack(anchor="w",pady=6)
        body=tk.Text(p,bg="#171221",fg="#f8f5ff",insertbackground="white",font=("Consolas",11),wrap="word",undo=True,relief="flat",height=9)
        body.pack(fill="both",expand=True)
        original=clipedit.slice_segments(clip.segments,clip.start,clip.end)
        generated=[original];displayed=[""]
        def show(rows):
            text="\n".join(f"{r['start']-clip.start:.3f} | {r['end']-clip.start:.3f} | {' '.join(r['text'].split())}" for r in rows)
            body.delete("1.0","end");body.insert("1.0",text);displayed[0]=text.strip()
        show(original)
        row=ttk.Frame(p);row.pack(fill="x",pady=6)
        ttk.Label(row,text="Источник речи").pack(side="left")
        names=[f"{n+1}: {t['title']}" for n,t in enumerate(self.media.audio)]
        selected_track=self.track(self.mic.get())
        if selected_track is None:selected_track=self.track(self.game.get())
        track=tk.StringVar(value=names[selected_track] if selected_track is not None and names else names[0] if names else "")
        ttk.Combobox(row,textvariable=track,values=names,state="readonly",width=24).pack(side="left",padx=6)
        msg=tk.StringVar(value="Whisper — локальная опциональная модель; загрузка при первом запуске.")
        def generate():
            if self.job or not names:return
            def ready(rows):
                if not win.winfo_exists():return
                generated[0]=rows;show(rows);msg.set(f"Распознано строк: {len(rows)}. Проверьте текст.")
            self.start_job(self.payload("caption_generate",clip=asdict(clip),track=names.index(track.get()),model=self.prefs["speech_model"],device=self.prefs["speech_device"]),ready,lambda error:msg.set("Ошибка: "+error[:280]) if win.winfo_exists() else None)
            msg.set("Идёт распознавание; прогресс в основном окне.")
        ttk.Button(row,text="Распознать речь",command=generate).pack(side="left")
        ttk.Button(row,text="Отменить задачу",command=self.cancel).pack(side="right")
        row=ttk.Frame(p);row.pack(fill="x",pady=4)
        style=tk.StringVar(value=self.prefs["caption_style"]);position=tk.StringVar(value=self.prefs["caption_position"])
        ttk.Label(row,text="Стиль всех экспортов").pack(side="left")
        ttk.Combobox(row,textvariable=style,values=["classic","pulse","minimal"],width=12,state="readonly").pack(side="left",padx=4)
        ttk.Label(row,text="Позиция").pack(side="left")
        ttk.Combobox(row,textvariable=position,values=["bottom","middle","top"],width=10,state="readonly").pack(side="left",padx=4)
        words=tk.BooleanVar(value=self.prefs["caption_words"]);srt=tk.BooleanVar(value=self.prefs["srt"])
        ttk.Checkbutton(p,text="Разбивать автоматические фразы по словам",variable=words).pack(anchor="w")
        ttk.Checkbutton(p,text="Сохранять отдельный файл SRT при экспорте",variable=srt).pack(anchor="w")
        title=tk.StringVar(value=clip.title)
        r=ttk.Frame(p);r.pack(fill="x",pady=4);ttk.Label(r,text="Заголовок ролика").pack(side="left");ttk.Entry(r,textvariable=title).pack(side="left",fill="x",expand=True,padx=6)
        ttk.Button(r,text="Подсказать",command=lambda:title.set(editing.suggested_title(replace(clip,title="",title_edited=False)))).pack(side="right")
        ttk.Label(p,textvariable=msg,style="Muted.TLabel",wraplength=635).pack(anchor="w",pady=6)
        def save():
            if self.job:return
            text=body.get("1.0","end").strip()
            try:
                if text==displayed[0]:rows=generated[0] # retain word timestamps
                else:
                    parsed=[]
                    for line in text.splitlines():
                        if not line.strip():continue
                        parts=line.split("|",2)
                        if len(parts)!=3:raise ValueError("Формат: начало | конец | текст")
                        parsed.append(tuple(x.strip().replace(",",".") if n<2 else x.strip() for n,x in enumerate(parts)))
                    rows=studio_pro.validate_caption_rows(parsed,clip.start,clip.end)
                c=replace(clip,segments=rows,transcript=" ".join(x["text"] for x in rows),captions_edited=True,title=editing.clean_title(title.get()),title_edited=True)
                self.prefs.update(caption_style=style.get(),caption_position=position.get(),caption_words=words.get(),srt=srt.get())
                self.subtitles.set(True);self.snapshot_prefs()
                new=list(self.clips);new[i]=c;win.destroy();self.save_list(new,i)
            except ValueError as e:messagebox.showinfo("Субтитры",str(e),parent=win)
        ttk.Button(p,text="Сохранить субтитры",style="Accent.TButton",command=save).pack(anchor="e",pady=4)
    def vertical_dialog(self):
        chosen=self.selected_clip()
        if chosen is None:return
        i,c=chosen
        win=tk.Toplevel(self.root);win.title("Кадрирование 9:16");win.geometry("740x705");win.transient(self.root);win.grab_set()
        p=ttk.Frame(win,padding=14);p.pack(fill="both",expand=True)
        ttk.Label(p,text="Композиция вертикального ролика",style="Title.TLabel").pack(anchor="w")
        left=ttk.Frame(p);left.pack(side="left",fill="both",expand=True,pady=8)
        right=ttk.Frame(p,padding=(10,0));right.pack(side="right",fill="both",expand=True,pady=8)
        canvas=tk.Label(left,bg="#08070c",text="Нажмите «Обновить кадр»",fg="white");canvas.pack(fill="both",expand=True)
        options={"Весь экран с размытием":"fit","Центральный кроп":"crop","Следить за движением":"follow","Обзор + крупный план":"dual","Обзор + автодвижение":"smart_dual"}
        active,pos=framing.resolve(c,self.layout_id());choice=tk.StringVar(value=next(k for k,v in options.items() if v==active))
        automatic=tk.BooleanVar(value=pos is None);x=tk.DoubleVar(value=pos[0]*100 if pos else 50);y=tk.DoubleVar(value=pos[1]*100 if pos else 50)
        zoom=tk.DoubleVar(value=framing.clip_zoom(c))
        at=tk.DoubleVar(value=max(c.start,min(c.end-.05,self.safe_at())))
        time_label=tk.StringVar()
        def set_at(v):time_label.set(f"Кадр: {float(v)-c.start:.1f} с")
        set_at(at.get())
        ttk.Label(right,text="Компоновка").pack(anchor="w")
        ttk.Combobox(right,textvariable=choice,values=list(options),state="readonly",width=27).pack(fill="x",pady=5)
        ttk.Checkbutton(right,text="Автопозиция / центр",variable=automatic).pack(anchor="w",pady=4)
        for label,var in (("Горизонтальная позиция",x),("Вертикальная позиция",y)):
            ttk.Label(right,text=label).pack(anchor="w",pady=(8,0));ttk.Scale(right,from_=0,to=100,variable=var,command=lambda v:automatic.set(False)).pack(fill="x")
        ttk.Label(right,text="Масштаб крупного плана (1×–2×)").pack(anchor="w",pady=(8,0));ttk.Scale(right,from_=1,to=2,variable=zoom).pack(fill="x")
        ttk.Label(right,textvariable=time_label).pack(anchor="w",pady=(10,0));ttk.Scale(right,from_=c.start,to=max(c.start,c.end-.05),variable=at,command=set_at).pack(fill="x",pady=5)
        ttk.Label(right,text="Позиция кадра фиксируется вручную, если сместить ползунок. В динамическом режиме этот снимок показывает исходный центр: движение рассчитывается при экспорте.",wraplength=290,style="Muted.TLabel").pack(anchor="w",pady=10)
        def modified():
            cfg=framing.settings(options[choice.get()],None if automatic.get() else (x.get()/100,y.get()/100))
            cfg["zoom"]=round(zoom.get(),3)
            if cfg["layout"] in ("follow","smart_dual") and cfg["position"] is None and framing.tracking_target(c):
                cfg.update(target=list(framing.tracking_target(c)),target_start=c.start)
            return replace(c,framing=cfg,framing_edited=True)
        def preview():
            if self.job:return
            def ready(data):
                if not win.winfo_exists():return
                pic=tk.PhotoImage(data=data)
                if pic.height()>520:pic=pic.subsample(2,2)
                canvas.configure(image=pic,text="");canvas.image=pic
            self.start_job(self.payload("vertical_preview",clip=asdict(modified()),time=at.get(),layout=self.layout_id()),ready,lambda error:canvas.configure(text="Ошибка: "+error[:100],image="") if win.winfo_exists() else None)
        def save():
            if self.job:return
            rows=list(self.clips);rows[i]=modified();win.destroy();self.save_list(rows,i)
        ttk.Button(right,text="Обновить кадр",command=preview).pack(fill="x",pady=5)
        ttk.Button(right,text="Сохранить для клипа",command=save,style="Accent.TButton").pack(fill="x",pady=5)
        win.after(60,preview)
    def target_dialog(self):
        chosen=self.selected_clip()
        if chosen is None:return
        i,c=chosen
        win=tk.Toplevel(self.root);win.title("Слежение за объектом • первый кадр клипа");win.geometry("890x610");win.transient(self.root);win.grab_set()
        panel=ttk.Frame(win,padding=14);panel.pack(fill="both",expand=True)
        ttk.Label(panel,text="Выберите контрастную часть героя на первом кадре",style="Title.TLabel").pack(anchor="w")
        ttk.Label(panel,text="Трекер следит за внешним видом выбранного участка, не распознаёт героя по имени. При потере объекта панорама удерживается.",wraplength=820,style="Muted.TLabel").pack(anchor="w",pady=6)
        canvas=tk.Canvas(panel,bg="#08070c",highlightthickness=0,width=800,height=450);canvas.pack(fill="both",expand=True)
        chosen_point=[];pic_ref=[]
        def ready(data):
            if not win.winfo_exists():return
            pic=tk.PhotoImage(data=data)
            pic_ref[:]=[pic];canvas.configure(width=pic.width(),height=pic.height())
            canvas.create_image(0,0,image=pic,anchor="nw")
        def select(e):
            if not pic_ref:return
            pic=pic_ref[0]
            if not 0<=e.x<pic.width() or not 0<=e.y<pic.height():return
            chosen_point[:]=[e.x/pic.width(),e.y/pic.height()];canvas.delete("cross")
            canvas.create_rectangle(e.x-12,e.y-12,e.x+12,e.y+12,outline="#b795ff",width=2,tags="cross")
        canvas.bind("<Button-1>",select)
        def save():
            if not chosen_point or self.job:return
            cfg=framing.settings("follow")
            cfg.update(target=chosen_point,target_start=c.start)
            rows=list(self.clips);rows[i]=replace(c,framing=cfg,framing_edited=True);win.destroy();self.save_list(rows,i)
        ttk.Button(panel,text="Сохранить цель для экспорта 9:16",style="Accent.TButton",command=save).pack(anchor="e",pady=8)
        self.start_job(self.payload("preview",time=c.start,width=800,height=450),ready)
    def cover_dialog(self):
        chosen=self.selected_clip()
        if chosen is None:return
        _,c=chosen
        win=tk.Toplevel(self.root);win.title("Обложка ролика");win.geometry("490x255");win.transient(self.root);win.grab_set()
        p=ttk.Frame(win,padding=18);p.pack(fill="both",expand=True)
        title=tk.StringVar(value=c.title or editing.suggested_title(c))
        ttk.Label(p,text="Заголовок обложки",style="Title.TLabel").pack(anchor="w",pady=(0,8))
        ttk.Entry(p,textvariable=title).pack(fill="x")
        ttk.Label(p,text="Используется текущий кадр клипа, выбранная компоновка и текст. PNG, 1080×1920.",wraplength=430,style="Muted.TLabel").pack(anchor="w",pady=14)
        def save():
            dest=filedialog.asksaveasfilename(parent=win,defaultextension=".png",filetypes=[("PNG","*.png")],initialfile="cover.png")
            if not dest:return
            job=self.payload("cover",clip=asdict(c),time=self.safe_at(),title=title.get(),dest=dest,layout=self.layout_id())
            win.destroy();self.start_job(job,lambda data:self.status.set("Обложка сохранена: "+data["path"]))
        ttk.Button(p,text="Создать PNG",style="Accent.TButton",command=save).pack(anchor="e")
    def preference_dialog(self):
        if self.job:return
        def ready(data):
            labels={"voice_mic":"Микрофон","voice_mix":"Игровой звук","combat":"Драка","hp":"Низкий HP","activity":"Прочее"}
            lines=[f"{labels.get(k,k)}: {p} ✓ / {n} ✕" for k,(p,n) in sorted(data.items())]
            messagebox.showinfo("Локальная персонализация","\n".join(lines) if lines else "Отметьте несколько найденных кандидатов кнопками ✓ и ✕. Убийства K/D/A не удаляются.")
        self.start_job({"kind":"personal_profile"},ready)
    def update_dialog(self):
        if self.job:return
        if os.name!="nt":messagebox.showinfo("Обновление","Установка обновлений доступна в Windows.");return
        win=tk.Toplevel(self.root);win.title("Обновление PulseClip AI");win.geometry("610x515");win.transient(self.root);win.grab_set()
        p=ttk.Frame(win,padding=18);p.pack(fill="both",expand=True)
        ttk.Label(p,text="Обновление • "+__version__,style="Title.TLabel").pack(anchor="w")
        ttk.Label(p,text="Обновление из доверенной папки или HTTPS-канала. Если канал настроен, приложение проверяет версию при запуске и может скачать архив само. Канал релизов задаётся при сборке. Независимой подписи издателя пока нет.",wraplength=555,style="Muted.TLabel").pack(anchor="w",pady=12)
        folder=tk.StringVar(value=self.prefs.get("update_folder","") or str(Path.home()/"Downloads"))
        row=ttk.Frame(p);row.pack(fill="x");ttk.Entry(row,textvariable=folder).pack(side="left",fill="x",expand=True)
        def browse():
            x=filedialog.askdirectory(parent=win)
            if x:folder.set(x)
        ttk.Button(row,text="Папка",command=browse).pack(side="right",padx=4)
        ttk.Label(p,text="Доверенный HTTPS-канал (необязательно)").pack(anchor="w",pady=(12,3))
        auto=tk.BooleanVar(value=self.prefs.get("auto_updates",True))
        def save_auto():
            self.prefs["auto_updates"]=auto.get();self.snapshot_prefs()
        ttk.Checkbutton(p,text="Проверять новые версии при запуске",variable=auto,command=save_auto).pack(anchor="w",pady=4)
        feed=tk.StringVar(value=self.prefs.get("update_feed",""))
        ttk.Entry(p,textvariable=feed).pack(fill="x")
        found=tk.StringVar(value="Обновление не проверено");candidate=[None];remote=[False]
        ttk.Label(p,textvariable=found,wraplength=555).pack(anchor="w",pady=10)
        def check():
            if self.job:return
            self.prefs["update_folder"]=folder.get();self.prefs["update_feed"]=feed.get().strip();self.snapshot_prefs()
            candidate[0]=None;remote[0]=False
            def ready(data):
                if not win.winfo_exists():return
                candidate[0]=data["feed"] if isinstance(data,dict) else data[1] if data else None;remote[0]=isinstance(data,dict)
                found.set("Доступна версия "+(data["version"] if remote[0] else data[2]) if data else "Подходящего нового архива нет")
            self.start_job({"kind":"update_remote_check","feed":feed.get().strip()} if feed.get().strip() else {"kind":"update_find","folder":folder.get()},ready,lambda error:found.set(error[:200]) if win.winfo_exists() else None)
        def install():
            if self.job:return
            if self.trim_originals:found.set("Сначала сохраните монтаж");return
            if not candidate[0]:found.set("Сначала проверьте канал или папку");return
            if not messagebox.askyesno("Доверенный архив","Устанавливайте только релизы из доверенного источника. Скачать (если HTTPS), проверить и открыть мастер установки?",parent=win):return
            def ready(data):
                if not win.winfo_exists():return
                try:os.startfile(data["installer"])
                except OSError as e:messagebox.showerror("Обновление",str(e),parent=win);return
                win.destroy();self.close()
            self.start_job({"kind":"update_remote_stage","feed":candidate[0]} if remote[0] else {"kind":"update_stage","archive":candidate[0]},ready,lambda error:found.set(error[:200]) if win.winfo_exists() else None)
        ttk.Button(p,text="Проверить обновления",command=check).pack(anchor="w",pady=4)
        ttk.Button(p,text="Установить обновление",command=install,style="Accent.TButton").pack(anchor="e",pady=8)
        rollback=Path(os.environ.get("LOCALAPPDATA",""))/"Programs"/"PulseClipAI"/"Rollback.ps1"
        def restore():
            if self.job or self.trim_originals:found.set("Сохраните изменения и дождитесь завершения операции");return
            if not messagebox.askyesno("Предыдущая версия","Закрыть Studio? После закрытия запустите Restore_Previous_Version.bat из архива, чтобы вернуть предыдущую установленную версию.",parent=win):return
            win.destroy();self.close()
        if rollback.is_file():ttk.Button(p,text="Вернуть предыдущую версию",command=restore).pack(anchor="w",pady=4)
        if feed.get().strip():win.after(120,check)
