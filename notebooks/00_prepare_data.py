# Databricks notebook source
# MAGIC %md
# MAGIC # 00 · Prepare benchmark audio
# MAGIC Downloads LibriSpeech `test-clean` and `test-other` (CC BY 4.0) from OpenSLR, samples short utterances,
# MAGIC builds long-form files by concatenating whole chapters, and writes everything to a UC volume and a reference table.

# COMMAND ----------

# MAGIC %pip install soundfile numpy --quiet

# COMMAND ----------

dbutils.widgets.text("catalog", "main")
dbutils.widgets.text("schema", "stt_benchmark")
dbutils.widgets.text("volume", "audio")
dbutils.widgets.text("reference_table", "reference")
dbutils.widgets.text("n_short_per_subset", "100")
dbutils.widgets.text("n_long", "10")

CATALOG = dbutils.widgets.get("catalog")
SCHEMA = dbutils.widgets.get("schema")
VOLUME = dbutils.widgets.get("volume")
N_SHORT = int(dbutils.widgets.get("n_short_per_subset"))
N_LONG = int(dbutils.widgets.get("n_long"))
VOL = f"/Volumes/{CATALOG}/{SCHEMA}/{VOLUME}"

# COMMAND ----------

import os, tarfile, urllib.request, random, glob, collections
import numpy as np, soundfile as sf

WORK = "/tmp/librispeech"
os.makedirs(WORK, exist_ok=True)
for subset in ["test-clean", "test-other"]:
    tgz = f"{WORK}/{subset}.tar.gz"
    if not os.path.exists(tgz):
        urllib.request.urlretrieve(f"https://www.openslr.org/resources/12/{subset}.tar.gz", tgz)
    with tarfile.open(tgz) as t:
        t.extractall(WORK, filter="data")

import shutil

def write_flac(dst, audio, sr):
    """Write locally, then copy. libsndfile can't seek back on the /Volumes FUSE mount, which leaves FLAC
    headers with total_samples = 0, and header-trusting decoders (soundfile.read) then fail."""
    tmp = f"/tmp/{os.path.basename(dst)}"
    sf.write(tmp, audio, sr, format="FLAC")
    shutil.copyfile(tmp, dst)
    os.remove(tmp)
    assert sf.info(dst).frames == len(audio), f"bad FLAC header: {dst}"

def load_subset(subset):
    """Return {utt_id: (flac_path, transcript)} for a LibriSpeech subset."""
    out = {}
    for trans in glob.glob(f"{WORK}/LibriSpeech/{subset}/*/*/*.trans.txt"):
        d = os.path.dirname(trans)
        for line in open(trans):
            uid, text = line.strip().split(" ", 1)
            out[uid] = (f"{d}/{uid}.flac", text)
    return out

# COMMAND ----------

rows = []
random.seed(42)

# Short-form: random utterances from each subset
for subset in ["test-clean", "test-other"]:
    utts = load_subset(subset)
    os.makedirs(f"{VOL}/short/{subset}", exist_ok=True)
    for uid in random.sample(sorted(utts), N_SHORT):
        src, text = utts[uid]
        audio, sr = sf.read(src)
        dst = f"{VOL}/short/{subset}/{uid}.flac"
        write_flac(dst, audio, sr)
        rows.append((uid, "short", subset, dst, len(audio) / sr, text))

# Long-form: concatenate every utterance in a chapter (0.3 s gap) -> realistic multi-minute recordings
clean = load_subset("test-clean")
chapters = collections.defaultdict(list)
for uid in sorted(clean):
    spk, chap, _ = uid.split("-")
    chapters[f"{spk}-{chap}"].append(uid)

def chapter_len(ch):
    return sum(sf.info(clean[u][0]).duration for u in chapters[ch])

longest = sorted(chapters, key=chapter_len, reverse=True)[:N_LONG]
os.makedirs(f"{VOL}/long", exist_ok=True)
gap = np.zeros(int(0.3 * 16000))
for ch in longest:
    pieces, texts = [], []
    for u in chapters[ch]:
        a, sr = sf.read(clean[u][0])
        pieces += [a, gap]
        texts.append(clean[u][1])
    audio = np.concatenate(pieces)
    dst = f"{VOL}/long/{ch}.flac"
    write_flac(dst, audio, 16000)
    rows.append((ch, "long", "test-clean", dst, len(audio) / 16000, " ".join(texts)))

# COMMAND ----------

df = spark.createDataFrame(rows, "id string, form string, subset string, path string, duration_s double, reference string")
REF = dbutils.widgets.get("reference_table")
df.write.mode("overwrite").option("overwriteSchema", "true").saveAsTable(f"{CATALOG}.{SCHEMA}.{REF}")
display(spark.sql(f"""SELECT form, subset, count(*) n, round(sum(duration_s)/60,1) minutes, round(avg(duration_s),1) avg_s
                       FROM {CATALOG}.{SCHEMA}.{REF} GROUP BY ALL ORDER BY ALL"""))
