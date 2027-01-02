"""HistData zips -> data/hd/<NQ|ES>_1m.csv.gz (UTC epoch, open, high, low, close). HistData time = EST, no DST (UTC-5)."""
import zipfile, glob, gzip, os, datetime as dt
base = os.path.dirname(os.path.abspath(__file__))
out = os.path.join(base, 'data', 'hd'); os.makedirs(out, exist_ok=True)
for pair, name in (('NSXUSD', 'NQ'), ('SPXUSD', 'ES')):
    rows = {}
    for z in sorted(glob.glob(os.path.join(base, 'data', 'histdata', pair + '_*.zip'))):
        try:
            zf = zipfile.ZipFile(z)
        except zipfile.BadZipFile:
            print('bad', z); continue
        for n in zf.namelist():
            if not n.endswith('.csv'): continue
            for line in zf.read(n).decode().splitlines():
                p = line.split(';')
                if len(p) < 5: continue
                t = int(dt.datetime.strptime(p[0], '%Y%m%d %H%M%S').replace(tzinfo=dt.timezone.utc).timestamp()) + 5 * 3600
                rows[t] = (p[1], p[2], p[3], p[4])
    with gzip.open(os.path.join(out, name + '_1m.csv.gz'), 'wt') as f:
        f.write('t,open,high,low,close\n')
        for t in sorted(rows):
            f.write('%d,%s,%s,%s,%s\n' % ((t,) + rows[t]))
    ts = sorted(rows)
    print(name, len(rows), dt.datetime.utcfromtimestamp(ts[0]), dt.datetime.utcfromtimestamp(ts[-1]))
