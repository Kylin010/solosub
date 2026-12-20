"""Per-user completion sound. Never change the Windows mixer or device settings."""
from threading import Thread
import io,math,sys,wave,array

def tone():
    rate=24000
    pcm=array.array("h",[0]*int(rate*.57))
    for note,(pitch,t0)in enumerate(((660,0.),(880,.14),(1109,.24))):
        for j in range(int(rate*.31)):
            t=j/rate
            env=min(t/.016,1.)*math.exp(-10.5*t)*min(1.,(.31-t)/.045)
            pcm[int(t0*rate)+j]+=round(3950*env*math.sin(2*math.pi*pitch*t))
    data=io.BytesIO()
    with wave.open(data,"wb")as wav:
        wav.setparams((1,2,rate,0,"NONE","not compressed"))
        wav.writeframes(pcm.tobytes())
    return data.getvalue()

def chime():
    if sys.platform!="win32":
        from PySide6.QtWidgets import QApplication
        if QApplication.instance():
            QApplication.beep()
        return
    def play():
        import winsound
        try:winsound.PlaySound(tone(),winsound.SND_MEMORY|winsound.SND_NODEFAULT)
        except (RuntimeError,OSError):pass
    Thread(target=play,daemon=True,name="SoloSub-finished").start()
