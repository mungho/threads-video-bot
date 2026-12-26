import subprocess, sys
# Original ambient pads: chord progressions of soft sines, generated from scratch (no third-party audio).
N = {"C3":130.81,"D3":146.83,"E3":164.81,"F3":174.61,"G3":196.00,"A3":220.00,"B3":246.94,
     "C4":261.63,"D4":293.66,"E4":329.63,"F4":349.23,"G4":392.00,"A4":440.00,"B4":493.88,"C5":523.25,"E5":659.25,"D5":587.33,"G5":783.99}
tracks = {
 "lofi_ambient_warm.mp3": [["C3","E4","G4","B4"],["A3","C4","E4","G4"],["F3","A4","C5","E5"],["G3","B4","D5","G5"]],
 "lofi_ambient_night.mp3": [["A3","C4","E4","G4"],["F3","A4","C5","E5"],["C3","E4","G4","B4"],["G3","B4","D5","G5"]],
 "lofi_ambient_soft.mp3": [["F3","A4","C5","E5"],["G3","B4","D5","G5"],["E3","G4","B4","D4"],["A3","C4","E4","G4"]],
}
chord_len, loops = 6.0, 5   # 4 chords x 6 s x 5 = 120 s
for name, prog in tracks.items():
    seq = (prog * loops)
    total = chord_len * len(seq)
    terms = []
    for i, ch in enumerate(seq):
        t0 = i * chord_len
        env = f"(between(t,{t0},{t0+chord_len+1.5}))*min(1,(t-{t0})/1.2)*max(0,min(1,({t0+chord_len+1.5}-t)/2.0))"
        for j, n in enumerate(ch):
            f = N[n]
            amp = 0.10 if j == 0 else 0.06
            terms.append(f"{env}*{amp}*(sin(2*PI*{f}*t)+0.3*sin(2*PI*{f*2.003}*t)+0.5*sin(2*PI*{f*0.998}*t))")
    expr = "+".join(terms)
    expr += f"+0.012*sin(2*PI*0.25*t)*sin(2*PI*{N['C5']}*t)"
    subprocess.run(["ffmpeg","-v","error","-y","-f","lavfi","-i",
        f"aevalsrc='{expr}':s=44100:d={total}",
        "-af","lowpass=f=2200,aecho=0.8:0.7:120|260:0.35|0.22,tremolo=f=0.15:d=0.25,afade=t=in:d=3,afade=t=out:st=%.1f:d=5,loudnorm=I=-20:TP=-2,aformat=channel_layouts=stereo"%(total-5),
        "-b:a","160k", name], check=True)
    print("ok", name)
