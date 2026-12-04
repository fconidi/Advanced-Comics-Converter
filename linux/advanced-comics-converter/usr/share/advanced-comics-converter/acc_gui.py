"""GTK conversion queue mirroring the ACC-Windows desktop workflow."""
from pathlib import Path
import threading

import gi
gi.require_version('Gtk','3.0')
from gi.repository import Gtk,Gdk,GLib,Gio

from acc_batch import Batch,discover_files
from acc_i18n import Translator,LANGUAGES
from comics_converter import VERSION
from acc_settings import save_settings


def add_button(box,text,callback):
    widget=Gtk.Button.new_with_label(text)
    widget.connect('clicked',callback)
    box.pack_start(widget,False,False,0)
    return widget


class AccWindow(Gtk.Window):
    def __init__(self,args):
        super().__init__(title='Advanced Comics Converter '+VERSION)
        self.args=args
        self.t=Translator(args.language)
        self.batch=None
        self.busy=False
        self.preparing=False
        self.preparation_cancel=threading.Event()
        self.destroyed=False
        self.scanning=False
        self.close_pending=False
        self.last_log=None
        self.preferences_warning=None
        self.entries={}
        self.rows={}
        self.set_default_size(1120,760)
        self.set_size_request(820,600)
        self.connect('delete-event',self.request_close)
        self.connect('destroy',self.on_destroy)
        self.root=Gtk.Box(orientation=Gtk.Orientation.VERTICAL,spacing=12,margin=16)
        self.add(self.root)
        self.subtitle=Gtk.Label(label=self.t('Subtitle'),xalign=0)
        self.subtitle.set_line_wrap(True)
        self.root.pack_start(self.subtitle,False,False,0)
        self.drop_area=Gtk.Frame()
        self.drop_label=Gtk.Label(label=self.t('DropText'),margin=12)
        self.drop_area.add(self.drop_label)
        self.drop_area.get_accessible().set_name(self.t('DropAccessible'))
        self.root.pack_start(self.drop_area,False,False,0)
        self.drag_dest_set(Gtk.DestDefaults.ALL,[Gtk.TargetEntry.new('text/uri-list',0,0)],Gdk.DragAction.COPY)
        self.connect('drag-data-received',self.drop)
        toolbar=Gtk.Box(spacing=8)
        self.add_files=add_button(toolbar,self.t('AddFiles'),self.choose_files)
        self.add_folder=add_button(toolbar,self.t('AddFolder'),lambda *_: self.choose_folder(False))
        self.remove=add_button(toolbar,self.t('Remove'),self.remove_selected)
        self.clear=add_button(toolbar,self.t('Clear'),self.clear_all)
        self.count=Gtk.Label(xalign=0)
        toolbar.pack_end(self.count,False,False,0)
        self.root.pack_start(toolbar,False,False,0)
        grid=Gtk.Grid(column_spacing=12,row_spacing=8)
        self.root.pack_start(grid,False,False,0)
        self.output_label=Gtk.Label(label=self.t('OutputLabel'),xalign=0)
        self.output=Gtk.Entry(text=str(args.output_directory or ''))
        self.output.set_hexpand(True)
        self.output.set_tooltip_text(self.t('OutputAccessible'))
        self.output.get_accessible().set_name(self.t('OutputAccessible'))
        self.browse=Gtk.Button.new_with_label(self.t('Browse'))
        self.browse.connect('clicked',lambda *_:self.choose_folder(True))
        grid.attach(self.output_label,0,0,1,1)
        grid.attach(self.output,1,0,1,1)
        grid.attach(self.browse,2,0,1,1)
        options=Gtk.Box(spacing=12)
        self.jobs_label=Gtk.Label(label=self.t('Threads'))
        self.jobs=Gtk.SpinButton.new_with_range(0,64,1)
        self.jobs.set_value(args.jobs)
        self.recursive=Gtk.CheckButton.new_with_label(self.t('Recursive'))
        self.recursive.set_tooltip_text(self.t('RecursiveHint'))
        self.recursive.set_active(args.recursive)
        self.force=Gtk.CheckButton.new_with_label(self.t('Force'))
        self.force.set_active(args.force)
        self.timeout_label=Gtk.Label(label=self.t('Timeout'))
        self.timeout=Gtk.SpinButton.new_with_range(1,1440,1)
        self.timeout.set_value(max(1,args.timeout_seconds/60))
        for widget in (self.jobs_label,self.jobs,self.recursive,self.force,self.timeout_label,self.timeout):
            options.pack_start(widget,False,False,0)
        self.root.pack_start(options,False,False,0)
        extra=Gtk.Box(spacing=12)
        self.quality_label=Gtk.Label(label=self.t('Quality'))
        self.quality=Gtk.SpinButton.new_with_range(0,100,1)
        self.quality.set_value(args.jpeg_quality or 0)
        extra.pack_start(self.quality_label,False,False,0)
        extra.pack_start(self.quality,False,False,0)
        self.language_label=Gtk.Label(label=self.t('Language'))
        self.language=Gtk.ComboBoxText()
        for code in LANGUAGES:
            self.language.append(code,self.t('Auto') if code=='auto' else code.upper())
        self.language.set_active_id(args.language)
        self.language.connect('changed',self.change_language)
        extra.pack_end(self.language,False,False,0)
        extra.pack_end(self.language_label,False,False,0)
        self.root.pack_start(extra,False,False,0)
        filters=Gtk.Box(spacing=8)
        self.search=Gtk.SearchEntry()
        self.search.set_placeholder_text(self.t('Search'))
        self.search.connect('search-changed',lambda *_:self.filtered.refilter())
        self.search.connect('changed',lambda *_:self.filtered.refilter())
        self.status_filter=Gtk.ComboBoxText()
        self.status_filter.append('ALL',self.t('AllStatuses'))
        for status in ('WAITING','SUCCESS','SKIP','FAIL','CANCELLED'):
            self.status_filter.append(status,self.t.status(status))
        self.status_filter.set_active_id('ALL')
        self.status_filter.connect('changed',lambda *_:self.filtered.refilter())
        filters.pack_start(self.search,True,True,0)
        filters.pack_start(self.status_filter,False,False,0)
        self.root.pack_start(filters,False,False,0)
        self.store=Gtk.ListStore(str,str,str,str,str)
        self.filtered=self.store.filter_new()
        self.filtered.set_visible_func(self.visible_row)
        self.tree=Gtk.TreeView(model=self.filtered)
        self.tree.get_accessible().set_name(self.t('ListAccessible'))
        self.tree.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)
        self.tree.get_selection().connect('changed',self.show_details)
        self.tree.connect('row-activated',self.open_pdf)
        for index,key in enumerate(('Comic','Status','Pages','Path','Duration')):
            column=Gtk.TreeViewColumn(self.t(key),Gtk.CellRendererText(),text=index)
            column.set_resizable(True)
            column.set_min_width(200 if index in (0,3) else 90)
            column.set_expand(index in (0,3))
            self.tree.append_column(column)
        scroll=Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.AUTOMATIC,Gtk.PolicyType.AUTOMATIC)
        scroll.add(self.tree)
        self.root.pack_start(scroll,True,True,0)
        self.details=Gtk.Label(label=self.t('DetailsHint'),xalign=0)
        self.details.set_line_wrap(True)
        self.details.set_selectable(True)
        self.details.set_max_width_chars(110)
        self.root.pack_start(self.details,False,False,0)
        self.progress=Gtk.ProgressBar()
        self.progress.set_show_text(True)
        self.root.pack_start(self.progress,False,False,0)
        self.status=Gtk.Label(label=self.t('ReadyAdd'),xalign=0)
        self.status.set_line_wrap(True)
        self.status.set_selectable(True)
        self.root.pack_start(self.status,False,False,0)
        actions=Gtk.Box(spacing=8)
        self.start=add_button(actions,self.t('Convert'),lambda *_:self.convert())
        self.cancel_button=add_button(actions,self.t('Cancel'),self.cancel)
        self.retry=add_button(actions,self.t('Retry'),lambda *_:self.convert(retry=True))
        self.log_button=add_button(actions,self.t('OpenLog'),self.open_log)
        self.copy_errors_button=add_button(actions,self.t('CopyErrors'),self.copy_errors)
        self.root.pack_start(actions,False,False,0)
        self.edit_controls=(self.add_files,self.add_folder,self.remove,self.clear,self.output,self.browse,
                            self.jobs,self.recursive,self.force,self.timeout,self.quality,self.language)
        self.update_accessibility()
        self.update_controls()
        self.show_all()
        if args.paths:
            GLib.idle_add(self.add_paths,args.paths)

    def update_controls(self):
        available=not self.busy and not self.scanning
        for widget in self.edit_controls:
            widget.set_sensitive(available)
        self.start.set_sensitive(available and bool(self.entries))
        self.retry.set_sensitive(available and any(value['Status'] in ('FAIL','CANCELLED') for value in self.entries.values()))
        self.cancel_button.set_sensitive(self.busy and not self.preparation_cancel.is_set() and (self.batch is None or not self.batch.cancel_file.exists()))
        self.filtered.refilter()
        self.log_button.set_sensitive(bool(self.last_log and self.last_log.exists()))
        self.count.set_text(self.t('ComicCount',len(self.entries)))
        self.copy_errors_button.set_sensitive(any(value.get('Status')=='FAIL' for value in self.entries.values()))

    def add_paths(self,paths):
        if self.busy or self.scanning:
            return False
        self.scanning=True
        recursive=self.recursive.get_active()
        self.update_controls()
        self.status.set_text(self.t('Checking'))
        def worker():
            try:
                files,error=discover_files(paths,recursive=recursive),None
            except (OSError,ValueError) as exc:
                files,error=[],exc
            GLib.idle_add(done,files,error)
        def done(files,error):
            if self.destroyed:
                return False
            self.scanning=False
            for path in files:
                key=str(path)
                if key not in self.entries:
                    self.entries[key]=dict(Status='WAITING',Pages=0,Output='',Message='')
                    self.rows[key]=self.store.append([path.name,self.t('Waiting'),'—',key,'—'])
            self.status.set_text(self.t.message({'Message':str(error)}) if error else self.t('ReadyOptions') if files else self.t('NoFiles'))
            self.update_controls()
            if self.close_pending:
                self.destroy()
            return False
        threading.Thread(target=worker,daemon=True).start()
        return False

    def choose_files(self,*_):
        dialog=Gtk.FileChooserDialog(title=self.t('AddFiles'),transient_for=self,action=Gtk.FileChooserAction.OPEN)
        dialog.add_buttons(Gtk.STOCK_CANCEL,Gtk.ResponseType.CANCEL,Gtk.STOCK_OPEN,Gtk.ResponseType.OK)
        dialog.set_select_multiple(True)
        filter=Gtk.FileFilter()
        filter.set_name('CBZ / CBR')
        for pattern in ('*.cbz','*.cbr','*.CBZ','*.CBR'):
            filter.add_pattern(pattern)
        dialog.add_filter(filter)
        if dialog.run()==Gtk.ResponseType.OK:
            self.add_paths(dialog.get_filenames())
        dialog.destroy()

    def choose_folder(self,output):
        dialog=Gtk.FileChooserDialog(title=self.t('OutputLabel' if output else 'SelectFolder'),transient_for=self,
                                    action=Gtk.FileChooserAction.SELECT_FOLDER)
        dialog.add_buttons(Gtk.STOCK_CANCEL,Gtk.ResponseType.CANCEL,Gtk.STOCK_OPEN,Gtk.ResponseType.OK)
        if dialog.run()==Gtk.ResponseType.OK:
            if output:
                self.output.set_text(dialog.get_filename())
            else:
                self.add_paths([dialog.get_filename()])
        dialog.destroy()

    def drop(self,widget,context,x,y,data,info,timestamp):
        paths=[Gio.File.new_for_uri(uri).get_path() for uri in (data.get_uris() or [])]
        paths=[path for path in paths if path]
        allowed=bool(paths) and not self.busy and not self.scanning
        if allowed:
            self.add_paths(paths)
        Gtk.drag_finish(context,allowed,False,timestamp)

    def remove_selected(self,*_):
        model,paths=self.tree.get_selection().get_selected_rows()
        keys=[model[path][3] for path in paths]
        for key in keys:
            self.store.remove(self.rows.pop(key))
            del self.entries[key]
        self.update_controls()

    def clear_all(self,*_):
        self.store.clear()
        self.entries.clear()
        self.rows.clear()
        self.details.set_text(self.t('DetailsHint'))
        self.update_controls()

    def confirm_force(self):
        dialog=Gtk.MessageDialog(transient_for=self,modal=True,message_type=Gtk.MessageType.QUESTION,
                                 buttons=Gtk.ButtonsType.OK_CANCEL,text=self.t('ConfirmForce'))
        answer=dialog.run()==Gtk.ResponseType.OK
        dialog.destroy()
        return answer

    def convert(self,retry=False):
        if self.busy or self.scanning:
            return
        paths=[path for path,event in self.entries.items() if not retry or event['Status'] in ('FAIL','CANCELLED')]
        if not paths:
            return
        if self.force.get_active() and not self.confirm_force():
            return
        options=dict(jobs=self.jobs.get_value_as_int(),output_dir=self.output.get_text() or None,
                     force=self.force.get_active(),timeout=self.timeout.get_value_as_int()*60,
                     max_archive_bytes=self.args.max_archive_bytes,max_image_pixels=self.args.max_image_pixels,
                     jpeg_quality=self.quality.get_value_as_int() or None,logfile=self.args.log_file)
        preferences=self.preference_values()
        self.batch=None
        self.busy=True
        self.preparing=True
        self.preparation_cancel=threading.Event()
        token=self.preparation_cancel
        self.status.set_text(self.t('Preparing'))
        self.update_controls()
        def prepare():
            warning=self.persist_preferences(preferences)
            batch,error=None,None
            try:
                batch=Batch(paths,**options,preparation_cancel=token,verified_paths=True)
            except (OSError,ValueError) as exc:
                error=exc
            GLib.idle_add(self.prepared,batch,error,paths,token,warning)
        threading.Thread(target=prepare,daemon=True).start()

    def prepared(self,batch,error,paths,token,warning=None):
        if self.destroyed:
            if batch: batch.cancel()
            return False
        self.preparing=False
        self.preferences_warning=warning
        if error:
            if token.is_set():
                for path in paths:
                    self.entries[path]=dict(Status='CANCELLED',Pages=0,Output='',Message=str(error),
                                            Code='CANCELLED',DurationSeconds=0)
                    self.store[self.rows[path]][1:3]=[self.t.status('CANCELLED'),'—']
            self.busy=False
            self.status.set_text(self.t.message({'Message':str(error)}))
            self.update_controls()
            if self.close_pending: self.destroy()
            return False
        self.batch=batch
        if token.is_set(): batch.cancel()
        self.last_log=batch.log_path
        for path in paths:
            self.entries[path]=dict(Status='WAITING',Pages=0,Output='',Message='')
            self.store[self.rows[path]][1:3]=[self.t('Waiting'),'—']
        self.progress.set_fraction(0)
        self.status.set_text(self.t('Cancelling') if token.is_set() else self.t('Started',batch.jobs))
        self.update_controls()
        GLib.timeout_add(100,self.poll)
        return False

    def preference_values(self):
        return dict(language=self.language.get_active_id(),recursive=self.recursive.get_active(),jobs=self.jobs.get_value_as_int(),
                    timeout_seconds=self.timeout.get_value_as_int()*60,
                    jpeg_quality=self.quality.get_value_as_int() or None,
                    output_directory=self.output.get_text() or None)

    @staticmethod
    def persist_preferences(values):
        try:
            save_settings(values)
        except (OSError,ValueError) as error:
            return str(error)
        return None

    def save_preferences(self):
        # Snapshot widgets here; filesystem I/O runs outside the GTK thread.
        values=self.preference_values()
        threading.Thread(target=self.persist_preferences,args=(values,),daemon=False).start()

    def on_destroy(self,*_):
        self.destroyed=True
        self.preparation_cancel.set()
        if self.batch and self.busy: self.batch.cancel()

    def poll(self):
        if self.destroyed:
            return False
        results_changed=False
        for event in self.batch.drain(limit=100):
            if event['Type']=='LogWarning':
                self.status.set_text(self.t('LogWarning',event['Message']))
                continue
            path=event['File']
            if path not in self.rows:
                continue
            row=self.store[self.rows[path]]
            if event['Type']=='Progress':
                row[1]=self.t(event.get('Stage','Checking'))
            elif event['Type']=='Result':
                self.entries[path]=event
                row[1]=self.t.status(event['Status'])
                row[2]=str(event['Pages'])
                row[4]=format(event.get('DurationSeconds',0),'.2f')+' s'
                results_changed=True
        if results_changed:
            self.filtered.refilter()
        results=list(self.batch.results.values())
        counts=[sum(event['Status']==status for event in results) for status in ('SUCCESS','SKIP','FAIL','CANCELLED')]
        completed=len(results)
        total=len(self.batch.tasks)
        self.progress.set_fraction(completed/total if total else 0)
        self.progress.set_text(self.t('Completed',completed,total))
        self.status.set_text(self.t('Summary',*counts))
        self.show_details()
        if not self.batch.done.is_set():
            return True
        # Drain after the done flag: a result may have arrived during this tick.
        if any(self.entries[path]['Status']=='WAITING' for path in self.batch.results):
            return True
        self.busy=False
        if self.preferences_warning:
            self.status.set_text(self.t('PreferencesWarning',self.preferences_warning)+'\n'+self.status.get_text())
        if self.batch.log_warning:
            self.status.set_text(self.t('LogWarning',self.batch.log_warning)+'\n'+self.status.get_text())
        self.update_controls()
        if self.close_pending:
            self.destroy()
        return False

    def cancel(self,*_):
        if self.busy:
            self.preparation_cancel.set()
            if self.batch: self.batch.cancel()
            self.cancel_button.set_sensitive(False)
            self.status.set_text(self.t('Cancelling'))

    def request_close(self,*_):
        if self.busy or self.scanning:
            self.close_pending=True
            self.cancel()
            self.status.set_text(self.t('Closing'))
            return True
        self.save_preferences()
        return False

    def show_details(self,*_):
        model,paths=self.tree.get_selection().get_selected_rows()
        if paths:
            key=model[paths[0]][3]
            self.details.set_text(key+'\n'+self.t.message(self.entries[key])+self.technical_detail(self.entries[key]))

    def visible_row(self,model,iterator,*_):
        key=model[iterator][3]
        event=self.entries.get(key,{})
        state=self.status_filter.get_active_id()
        query=self.search.get_text().casefold()
        return (state in (None,'ALL') or event.get('Status')==state) and query in key.casefold()

    def technical_detail(self,event):
        message=str(event.get('Message',''))
        if message and message!=self.t.message(event):
            return '\n'+self.t('TechnicalDetails')+': '+message
        return ''

    def copy_errors(self,*_):
        text='\n\n'.join(path+'\n'+self.t.message(event)+self.technical_detail(event)
                           for path,event in self.entries.items() if event.get('Status')=='FAIL')
        Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(text,-1)

    def update_accessibility(self):
        for widget,key in ((self.output,'OutputAccessible'),(self.drop_area,'DropAccessible'),
                           (self.tree,'ListAccessible'),(self.jobs,'Threads'),(self.timeout,'Timeout'),
                           (self.quality,'Quality'),(self.language,'Language'),(self.search,'Search'),
                           (self.status_filter,'AllStatuses'),(self.progress,'Completed')):
            widget.get_accessible().set_name(self.t(key,0,0) if key=='Completed' else self.t(key))

    def launch_uri(self,path):
        try:
            Gio.AppInfo.launch_default_for_uri(Path(path).absolute().as_uri(),None)
        except GLib.Error as error:
            self.status.set_text(str(error))

    def open_pdf(self,tree,path,column):
        event=self.entries[self.filtered[path][3]]
        if event['Status'] in ('SUCCESS','SKIP') and Path(event['Output']).is_file():
            self.launch_uri(event['Output'])

    def open_log(self,*_):
        if self.last_log:
            self.launch_uri(self.last_log)

    def change_language(self,*_):
        self.t=Translator(self.language.get_active_id())
        self.subtitle.set_text(self.t('Subtitle'))
        self.drop_label.set_text(self.t('DropText'))
        for widget,key in ((self.add_files,'AddFiles'),(self.add_folder,'AddFolder'),(self.remove,'Remove'),
                           (self.clear,'Clear'),(self.browse,'Browse'),(self.recursive,'Recursive'),(self.force,'Force'),(self.start,'Convert'),
                           (self.cancel_button,'Cancel'),(self.retry,'Retry'),(self.log_button,'OpenLog'),
                           (self.copy_errors_button,'CopyErrors')):
            widget.set_label(self.t(key))
        for widget,key in ((self.output_label,'OutputLabel'),(self.jobs_label,'Threads'),
                           (self.timeout_label,'Timeout'),(self.quality_label,'Quality'),(self.language_label,'Language')):
            widget.set_text(self.t(key))
        self.output.set_tooltip_text(self.t('OutputAccessible'))
        self.recursive.set_tooltip_text(self.t('RecursiveHint'))
        self.search.set_placeholder_text(self.t('Search'))
        active=self.status_filter.get_active_id()
        self.status_filter.remove_all()
        self.status_filter.append('ALL',self.t('AllStatuses'))
        for status in ('WAITING','SUCCESS','SKIP','FAIL','CANCELLED'):
            self.status_filter.append(status,self.t.status(status))
        self.status_filter.set_active_id(active)
        self.update_accessibility()
        for column,key in zip(self.tree.get_columns(),('Comic','Status','Pages','Path','Duration')):
            column.set_title(self.t(key))
        for path,event in self.entries.items():
            self.store[self.rows[path]][1]=self.t.status(event['Status'])
        self.status.set_text(self.t('ReadyOptions'))
        self.show_details()
        self.update_controls()


def run_gui(args):
    if not Gtk.init_check()[0]:
        raise RuntimeError('GTK display unavailable')
    window=AccWindow(args)
    window.connect('destroy',lambda *_:Gtk.main_quit())
    Gtk.main()
    return 0
