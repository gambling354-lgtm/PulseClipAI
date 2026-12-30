"""Optional actual Tk smoke test: run on a computer with a desktop session."""
import tempfile,time,unittest,tkinter as tk
from pathlib import Path
from unittest.mock import patch
from pulseclip import app,storage,demo,catalog
class GuiSmoke(unittest.TestCase):
    def test_studio(self):
        try:root=tk.Tk()
        except tk.TclError as e:self.skipTest("Desktop display unavailable: "+str(e))
        with tempfile.TemporaryDirectory() as d,patch.object(storage,"ROOT",Path(d)):
            root.withdraw()
            a=app.App(root)
            # The resize gate must defer expensive canvas/preview work until
            # the top-level window stops receiving Configure events.
            from types import SimpleNamespace
            a._root_configure(SimpleNamespace(widget=root))
            self.assertTrue(a._resize_in_progress)
            a._finish_root_resize()
            self.assertFalse(a._resize_in_progress)
            # History/catalog reads are asynchronous and must not block Tk.
            original_rows=app.archive.list_rows
            with patch.object(app.archive,"list_rows",side_effect=lambda *args: (time.sleep(.25),original_rows(*args))[1]):
                started=time.perf_counter();a.refresh_history()
                self.assertLess(time.perf_counter()-started,.10)
            root.deiconify();root.geometry("1280x900");root.update()
            # Stress several maximize-like geometry changes and ensure the
            # debounced resize handler settles without spawning previews.
            for geometry in ("1600x900","1900x1000","1280x900","1800x980"):
                root.geometry(geometry);root.update();time.sleep(.03);root.update()
            deadline=time.monotonic()+3
            while a._resize_in_progress and time.monotonic()<deadline:
                root.update();time.sleep(.02)
            self.assertFalse(a._resize_in_progress)
            self.assertTrue(a.theme_images, "Rounded ttk theme did not install")
            a.cfg["output"]=str(Path(d)/"clips")
            a.cfg.update(count=3,length=12,nvenc=False,fps="30",quality="fast")
            def wait():
                limit=time.monotonic()+120
                while a.worker and time.monotonic()<limit:
                    root.update();time.sleep(.03)
                root.update();self.assertIsNone(a.worker)
            try:
                p=demo.create(Path(d)/"demo.mkv");a.load(str(p));wait()
                self.assertIsNotNone(a.media)
                # Simulate rapid resize/seek/selection activity. Preview work
                # must be coalesced rather than spawning many ffmpeg workers.
                for t in (1,2,3,4,5,6,7,8):
                    a.seek.set(t);a.on_seek(str(t));root.update()
                deadline=time.monotonic()+15
                while a._preview_thread and time.monotonic()<deadline:
                    root.update();time.sleep(.02)
                self.assertTrue(root.winfo_exists())
                a.save_markers([{"time":9,"label":"Тестовая метка"}])
                a.start_analysis();wait();self.assertGreaterEqual(len(a.clips),2)
                a.tree.selection_set("0");root.update();a.favorite();a.rate(1)
                self.assertTrue(a.clips[0].favorite);self.assertEqual(a.clips[0].rating,1)
                a.export_jobs([a.clips[0]],quiet=True);wait()
                self.assertEqual(len(list((Path(d)/"clips").glob("*.mp4"))),1)
                self.assertEqual(len(catalog.rows()),1)
                a.refresh_catalog()
                deadline=time.monotonic()+5
                while not a.catalog_tree.get_children() and time.monotonic()<deadline:
                    root.update();time.sleep(.02)
                self.assertEqual(len(a.catalog_tree.get_children()),1)
                a.load(str(p));wait();self.assertEqual(a.source_markers[0]["label"],"Тестовая метка")
            finally:a.close()
if __name__=="__main__":unittest.main()
