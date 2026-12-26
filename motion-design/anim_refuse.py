import sys, os, numpy as np, render_greeting as R, matplotlib.image as mpimg
import design_refuse as DR
R.G = DR  # render the refuse motion instead of the greeting
out, part, nparts = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
os.makedirs(out, exist_ok=True)
R.W, R.H = 640, 480; R.SPAN = 0.70; R.CEN = np.array([0.02, 0.0, 0.22]); R.VIEW = (12.0, -35.0)
fps = 12.5
times = np.arange(0.0, 7.0, 1.0/fps)
for k, t in enumerate(times):
    if k % nparts != part: continue
    img, _ = R.frame_image(t)
    mpimg.imsave(os.path.join(out, f"f{k:04d}.png"), np.clip(img, 0, 1))
print("done", part)
