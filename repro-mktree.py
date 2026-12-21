# Hidden subtree whose leaves hold one link each: the 1.5.5 peer walks every
# leaf but reports none of them as empty and transfers no file from them.
import os, sys
big, n = sys.argv[1], int(sys.argv[2])
os.makedirs(big, exist_ok=True)
with open(os.path.join(big, 'visible.txt'), 'w') as f:
    f.write('visible')
per = 500
for i in range((n + per - 1) // per):
    d = os.path.join(big, '.cache', 'd%d' % i)
    os.makedirs(d, exist_ok=True)
    for k in range(min(per, n - i * per)):
        leaf = os.path.join(d, 'e%d' % k)
        os.mkdir(leaf)
        os.symlink('missing', os.path.join(leaf, 'l'))
