"""Glue between the local audio/video engine and the Qt views. No model access."""
from __future__ import annotations
import bisect
from collections import deque
from pathlib import Path
import time
import av
from PySide6.QtWidgets import (
    QDialog,QFileDialog,QLabel,QWidget,QSlider,QComboBox,QApplication,
    QPlainTextEdit,QSizePolicy
)
from PySide6.QtGui import QImage,QPainter,QKeySequence,QShortcut
from PySide6.QtCore import Qt,QTimer,Signal,QRectF

from . import media
from .hoist import icon
from .studio_widgets import STYLE,button,row,stack,label

def clock(v):
    v=int(max(v,0))
    return (f"{v//3600}:"if v>=3600 else "")+f"{v//60%60:02d}:{v%60:02d}"

def picture(arr):
    return QImage(arr.data,arr.shape[1],arr.shape[0],arr.strides[0],QImage.Format.Format_RGB888).copy()

class Canvas(QWidget):
    def __init__(self,owner):
        super().__init__()
        self.owner=owner
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Expanding)
    def paintEvent(self,e):
        s=self.owner
        p=QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            s.art.paint_player(p,QRectF(self.rect()),s.frame,s.caption(),s.mode,s.name,s.position,s.playing,s.caption_position)
        finally:p.end()
    def mouseReleaseEvent(self,e):
        if e.button()==Qt.MouseButton.LeftButton:
            s=self.owner
            if s.mode=="empty":s.requestFile.emit()
            else:s.toggle()

class Player(QWidget):
    requestFile=Signal()
    problem=Signal(str)
    def __init__(self,parent=None,*,audio_out=None):
        super().__init__(parent)
        from . import neon_media
        self.art=neon_media
        self.audio_out=audio_out
        self.mode="empty";self.file=None;self.name="";self.track=1
        self.frame=None;self.position=0.;self.length=0.
        self.video=None;self.audio=None;self.last_frame=None;self.dragging=False;self.floating=False
        self.rows=[];self.times=[];self.subtitle=None
        self.layout_tracks = []
        self.caption_position=(50,4)
        self.canvas=Canvas(self)
        self.controls=QWidget()
        self.play=button("",style="quiet");self.full=button("",style="quiet")
        self.mute=button("",style="quiet");self.mute.setCheckable(True)
        self.cc=button("字幕");self.cc.setCheckable(True)
        self.time=QLabel("00:00 / 00:00")
        self.slider=QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0,1000);self.slider.setAccessibleName("视频进度")
        self.slider.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Fixed)
        self.slider.setMinimumWidth(20)
        self.play.clicked.connect(self.toggle)
        self.slider.sliderPressed.connect(self.begin_seek)
        self.slider.sliderReleased.connect(self.end_seek)
        self.slider.sliderMoved.connect(lambda v:self.seek(v/1000))
        self.slider.valueChanged.connect(self.moved)
        self.full.clicked.connect(self.fullscreen)
        self.mute.toggled.connect(self.volume)
        self.cc.toggled.connect(self.captions)
        self.tick=QTimer(self);self.tick.setInterval(20);self.tick.timeout.connect(self.update_frame)
        self.art.setup_player(self)
        self.controls.hide()
        self.cc.hide()
        self.full.setIcon(icon("expand","#91bfbf",17))
        self.full.setAccessibleName("全屏");self.full.setToolTip("全屏预览 · Esc 返回")
        self.volume(False);self.show_play()
        self.setMinimumSize(280,132)
        self.setSizePolicy(QSizePolicy.Policy.Ignored,QSizePolicy.Policy.Expanding)
        self.canvas.setAccessibleName("点击导入，播放或暂停")

    @property
    def playing(self):return self.audio is not None
    def show_play(self):
        state="暂停" if self.playing else "播放"
        self.play.setIcon(icon("pause"if self.playing else"play","#75e6c4",18))
        self.play.setToolTip(state);self.play.setAccessibleName(state)
    def volume(self,on):
        if self.audio:self.audio.muted=on
        self.mute.setIcon(icon("audio_off" if on else "audio_on","#dde7ed",17))
        self.mute.setToolTip("恢复声音"if on else"预览静音");self.mute.setAccessibleName(self.mute.toolTip())
    def caption(self):
        if not self.cc.isChecked():return ""
        if self.layout_tracks:
            result=[]
            for starts,rows in self.layout_tracks:
                i=bisect.bisect_right(starts,self.position)-1
                result.append(rows[i][2] if i>=0 and self.position<rows[i][1] else "")
            return tuple(result) if len(result)>1 else result[0]
        i=bisect.bisect_right(self.times,self.position)-1
        return self.rows[i][2]if i>=0 and self.position<self.rows[i][1]else""
    def captions(self,on):
        self.cc.setToolTip("隐藏上方字幕" if on else "显示上方字幕")
        self.canvas.update()
    def change_subtitle(self,source):
        source=Path(source)if source else None
        if source and source==self.subtitle:return
        self.layout_tracks = []
        try:self.rows=media.cues(source)
        except Exception:self.rows=[];self.problem.emit("无法加载这份字幕，请确认 SRT 时间格式。")
        self.times=[row[0]for row in self.rows];self.subtitle=source
        self.cc.setVisible(bool(self.rows));self.cc.setChecked(bool(self.rows));self.canvas.update()
    def unload(self):
        self.pause();self.tick.stop()
        if self.video:self.video.close()
        self.video=None;self.last_frame=None;self.frame=None
        self.mode="empty";self.file=None;self.length=0.;self.position=0.;self.name=""
        self.change_subtitle(None);self.controls.hide();self.canvas.update()
    def load(self,path,track=1,subtitle=None,title=None):
        path=Path(path)
        if self.file==path and track==self.track:
            self.change_subtitle(subtitle)
            return
        self.unload()
        try:
            with av.open(str(path))as c:
                if track>len(c.streams.audio) or track<1:raise ValueError()
                s=c.streams.audio[track-1]
                self.length=(c.duration/av.time_base if c.duration else float((s.duration or 0)*s.time_base))
                self.mode="video" if c.streams.video else "audio"
            self.file=path;self.track=track
            self.name=title or path.stem
            self.controls.show()
            self.slider.setRange(0,max(1,round(self.length*1000)))
            self.slider.setPageStep(3000)
            if self.mode=="video":self.video=media.Pictures(path)
            self.change_subtitle(subtitle)
            self.seek(0)
            self.tick.start()
        except Exception:
            self.unload()
            self.problem.emit("无法打开本地音轨，请检查文件和所选声道。")
    def pause(self):
        if self.audio:self.audio.close();self.audio=None
        self.show_play()
    def toggle(self):
        if self.mode=="empty":return
        if self.playing:self.pause();return
        if self.position>=self.length-.01:self.seek(0.)
        self.audio=media.Playback(self.file,self.track,self.position,muted=self.mute.isChecked(),output=self.audio_out)
        self.last_error="";self.show_play();self.tick.start()
    def begin_seek(self):
        self.dragging=self.playing;self.pause()
    def end_seek(self):
        self.seek(self.slider.value()/1000)
        if self.dragging:self.toggle()
        self.dragging=False
    def moved(self,value):
        if not self.slider.isSliderDown():self.seek(value/1000)
    def seek(self,seconds):
        active=self.playing
        if active:self.pause()
        self.position=max(0.,min(seconds,self.length))
        if self.video:
            self.video.request(self.position)
            self.requested_at=time.monotonic()
            self.tick.start()
        self.labels()
        if active and self.position<self.length:self.toggle()
    def labels(self):
        self.slider.blockSignals(True);self.slider.setValue(round(self.position*1000));self.slider.blockSignals(False)
        self.time.setText(clock(self.position)+" / "+clock(self.length+.5));self.canvas.update()
    def update_frame(self):
        if self.audio:
            self.position=min(self.audio.now,self.length)
            if self.audio.error and self.audio.error!=self.last_error:
                self.last_error=self.audio.error;self.problem.emit(self.audio.error)
            if self.video:self.video.request(self.position)
            if self.position>=self.length:self.pause()
            self.labels()
        if self.video:
            item=self.video.last
            if item and item[0]!=self.last_frame:
                self.frame=picture(item[1]);self.last_frame=item[0];self.canvas.update()
            if self.video.error:
                self.problem.emit(self.video.error);self.video.close();self.video=None
            elif not self.playing and (self.last_frame is not None and abs(self.position-self.last_frame)<.050 or time.monotonic()-self.requested_at>4):
                self.tick.stop()
        elif not self.playing:self.tick.stop()
    def fullscreen(self):
        if self.floating:
            self.window().close();return
        parent=self.parentWidget()
        if not parent:return
        holder=QWidget()
        if not parent.layout()or not parent.layout().replaceWidget(self,holder):return
        dialog=QDialog(self.window());dialog.setStyleSheet("background:#091319;")
        panel=stack(dialog)
        panel.addWidget(self)
        self.floating=True;self.show()
        QShortcut(QKeySequence("Space"),dialog).activated.connect(self.toggle)
        dialog.showFullScreen()
        dialog.exec()
        self.floating=False;panel.removeWidget(self)
        self.setParent(parent);parent.layout().replaceWidget(holder,self);holder.deleteLater();self.show()
        dialog.deleteLater()
    def closeEvent(self,e):
        self.unload();super().closeEvent(e)

class Levels(QWidget):
    def __init__(self,owner):
        super().__init__();self.owner=owner
    def paintEvent(self,e):
        p=QPainter(self);r=self.owner.capture
        try:self.owner.art.paint_levels(p,QRectF(self.rect()),list(self.owner.values),bool(r and r.recording),bool(r and r.paused))
        finally:p.end()

class Recorder(QDialog):
    def __init__(self,parent,directory,*,sources=None,backend=None):
        super().__init__(parent)
        from . import neon_media
        self.art=neon_media
        self.setStyleSheet(STYLE);self.directory=Path(directory);self.path=None;self.transcribe=False
        self.capture=None;self.backend=backend
        self.device=QComboBox();self.device.setAccessibleName("麦克风")
        self.values=deque([0.]*86,maxlen=86)
        self.meter=Levels(self)
        self.clock=QLabel("00:00");self.state=QLabel("准备录音");self.state.setWordWrap(True)
        self.start=button("开始录音");self.finish=button("停止并保存")
        self.listen=button("试听");self.use=button("转成文字");self.keep=button("仅保存")
        self.art.setup_recorder(self)
        self.setWindowTitle("口播录稿 · solosub")
        self.timer=QTimer(self);self.timer.setInterval(45);self.timer.timeout.connect(self.progress)
        self.start.clicked.connect(self.record);self.finish.clicked.connect(self.stop)
        self.keep.clicked.connect(self.accept);self.use.clicked.connect(self.convert);self.listen.clicked.connect(self.review)
        try:
            for index,name,rate in (sources or media.devices)():
                self.device.addItem(name,(index,rate))
        except Exception:pass
        if not self.device.count():self.state.setText("没有可用的麦克风。可先检查输入设备，或导入已有录音。")
        self.controls()
    def controls(self):
        busy=bool(self.capture and self.capture.recording)
        self.device.setEnabled(not busy)
        self.start.setEnabled(self.device.count()>0 and not self.path)
        self.finish.setEnabled(busy)
        for w in (self.listen,self.use,self.keep):w.setEnabled(bool(self.path and not busy))
    def record(self):
        if self.capture and self.capture.recording:
            self.capture.paused=not self.capture.paused
            self.start.setText("继续录音"if self.capture.paused else"暂停")
            self.state.setText("录音已暂停" if self.capture.paused else "正在录音");return
        if self.path or not self.device.count():return
        index,rate=self.device.currentData()
        try:
            self.capture=media.Capture(self.directory,source=self.backend or media.sound().RawInputStream)
            self.capture.start(index,rate)
        except Exception:
            self.state.setText("无法打开麦克风，检查系统麦克风权限或选择其他设备。")
            self.controls();return
        self.state.setText("正在录音");self.start.setText("暂停");self.timer.start();self.controls()
    def progress(self):
        c=self.capture
        if c.error:self.stop();return
        self.clock.setText(clock(c.frames/max(1,c.rate)))
        if not c.paused:self.values.append(c.level**.52)
        self.meter.update()
    def stop(self):
        self.timer.stop()
        try:
            if self.capture:
                self.path=self.capture.stop()
                self.clock.setText(clock(self.capture.frames/max(1,self.capture.rate)))
                warn=self.capture.error or ("录音中检测到设备掉帧，建议试听。" if self.capture.dropped else "")
                self.state.setText(warn or ("已保存到本机，可以试听。" if self.path else "暂无录音内容，请重新录制。"))
                if self.path:self.state.setToolTip(str(self.path))
        except Exception:self.state.setText("无法完成保存，请检查录音目录。")
        self.start.setText("已录制" if self.path else "开始录音")
        self.meter.update();self.controls()
    def convert(self):
        if self.path:self.transcribe=True;self.accept()
    def review(self):
        if not self.path:return
        d=QDialog(self);d.setWindowTitle("试听录音");d.resize(600,310)
        view=Player();stack(d).addWidget(view);view.load(self.path);view.toggle()
        d.exec();view.unload()
    def done(self,result):
        if self.capture and self.capture.recording:self.stop()
        super().done(result)

def edit_script(parent,path):
    d=QDialog(parent);d.setStyleSheet(STYLE);d.setWindowTitle("口播文稿 · solosub");d.resize(680,550)
    content=stack(d,(22,20,22,18),15)
    content.addWidget(label("口播文稿","h1"))
    original=Path(path).read_text("utf-8-sig")
    editor=QPlainTextEdit();editor.setPlainText(original);editor.setStyleSheet("font-size:17px;padding:10px")
    content.addWidget(editor,1);r=row()
    status=label("原始文稿已保存。修改后可另存一份。");status.setWordWrap(True);r.addWidget(status,1)
    def copy():
        QApplication.clipboard().setText(editor.toPlainText());status.setText("已复制全文")
    def export():
        f,_=QFileDialog.getSaveFileName(d,"另存为",str(path.with_name("口播文稿-编辑.txt")),"文本文档 (*.txt)")
        if f:
            try:Path(f).write_text(editor.toPlainText(),encoding="utf-8-sig");status.setText("文稿已保存")
            except OSError:status.setText("无法写入，请另选目录。")
    cp=button("复制全文","copy");cp.clicked.connect(copy);r.addWidget(cp)
    save=button("另存为 TXT",style="primary");save.clicked.connect(export);r.addWidget(save)
    content.addLayout(r);d.exec()
