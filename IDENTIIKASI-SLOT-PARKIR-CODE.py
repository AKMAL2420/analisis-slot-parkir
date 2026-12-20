import ast
import os
import pickle
import re

import cv2
import cvzone
import numpy as np
import tkinter as tk

from tkinter import filedialog, messagebox

# ==============================
# KONFIGURASI
# ==============================

WIDTH = 107          # ukuran slot bawaan (kalau file posisi hanya berisi x,y)
HEIGHT = 48
THRESHOLD = 900      # batas piksel untuk slot ukuran bawaan (WIDTH x HEIGHT)
MIN_SIZE = 10        # slot lebih kecil dari ini (px) dianggap salah klik

CAM_WIDTH = 1280     # resolusi kamera (dipakai sama di editor & deteksi)
CAM_HEIGHT = 720

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Daftar slot: tiap item (x, y, w, h)
posList = []
cap = None

# Sumber gambar: video file atau kamera real-time
sumber = {"mode": None, "video": "", "kamera": 0}

# Slot yang sedang diedit di editor (dipakai mouse handler)
edit_slots = []
drag = {"start": None, "now": None}

# Widget GUI (dibuat di build_gui)
root = None
video_path = None      # teks yang ditampilkan: path video / info kamera
posisi_path = None
status = None
kamera_idx = None


# ==============================
# MEMBACA FILE POSISI (.py / pickle)
# ==============================

NAMA_VARIABEL = ("poslist", "pos_list", "positions", "position", "pos",
                 "slots", "slot", "koordinat", "coords", "carparkpos")


def _normalisasi(data):
    """
    Ubah data apa pun yang mirip daftar slot menjadi list (x, y, w, h).
    Menerima item (x, y) atau (x, y, w, h), juga dict dari file pickle
    ({"slots": [...]} atau {"pos": [...], "w":.., "h":..}).
    Return None kalau bentuknya tidak cocok.
    """
    w_def, h_def = WIDTH, HEIGHT

    if isinstance(data, dict):
        w_def = data.get("w", WIDTH)
        h_def = data.get("h", HEIGHT)
        for kunci in ("slots", "pos", "posList", "positions"):
            if kunci in data:
                data = data[kunci]
                break
        else:
            return None

    if not isinstance(data, (list, tuple)) or len(data) == 0:
        return None

    hasil = []
    for item in data:
        if not isinstance(item, (list, tuple)):
            return None
        if not all(isinstance(n, (int, float)) for n in item):
            return None
        if len(item) == 2:
            x, y = item
            hasil.append((int(x), int(y), int(w_def), int(h_def)))
        elif len(item) == 4:
            x, y, w, h = item
            hasil.append((int(x), int(y), int(w), int(h)))
        else:
            return None
    return hasil


def baca_file_py(path):
    """
    Baca file .py berisi daftar koordinat, TANPA menjalankan kodenya
    (hanya membaca nilai literal), misalnya:
        posList = [(50, 192), (157, 192), ...]
    """
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        teks = f.read()

    kandidat = []   # (prioritas, hasil)

    try:
        tree = ast.parse(teks)
    except SyntaxError:
        tree = None

    if tree is not None:
        for node in ast.walk(tree):
            nama = None
            nilai = None
            if isinstance(node, ast.Assign) and node.targets:
                target = node.targets[0]
                if isinstance(target, ast.Name):
                    nama = target.id
                nilai = node.value
            elif isinstance(node, ast.AnnAssign) and node.value is not None:
                if isinstance(node.target, ast.Name):
                    nama = node.target.id
                nilai = node.value
            elif isinstance(node, ast.Expr):
                nilai = node.value

            if nilai is None:
                continue
            try:
                data = ast.literal_eval(nilai)
            except Exception:
                continue

            hasil = _normalisasi(data)
            if hasil:
                prioritas = 0 if (nama and nama.lower() in NAMA_VARIABEL) else 1
                kandidat.append((prioritas, hasil))

    if kandidat:
        kandidat.sort(key=lambda k: k[0])
        return kandidat[0][1]

    # Cadangan: ambil semua pasangan angka "(x, y)" / "[x, y]" dari teks
    pasangan = re.findall(r"[\(\[]\s*(-?\d+)\s*,\s*(-?\d+)\s*[\)\]]", teks)
    if pasangan:
        return [(int(x), int(y), WIDTH, HEIGHT) for x, y in pasangan]

    raise ValueError("Tidak ditemukan daftar koordinat di file .py ini.")


def baca_file_pickle(path):
    with open(path, "rb") as f:
        data = pickle.load(f)
    hasil = _normalisasi(data)
    if not hasil:
        raise ValueError("Isi file pickle bukan daftar koordinat slot.")
    return hasil


def baca_file_posisi(path):
    """Pilih cara baca berdasarkan jenis file."""
    if path.lower().endswith(".py"):
        return baca_file_py(path)

    try:
        return baca_file_pickle(path)
    except Exception as err_pickle:
        # Kalau ternyata file teks biasa berisi koordinat, coba sebagai .py
        try:
            return baca_file_py(path)
        except Exception:
            raise err_pickle


# ==============================
# MENYIMPAN FILE POSISI (.py / pickle)
# ==============================

def simpan_file_posisi(slots, path):
    """Tulis slot ke file. .py -> posList = [...], .pkl -> pickle list."""
    if path.lower().endswith((".pkl", ".pickle", ".dat")):
        with open(path, "wb") as f:
            pickle.dump([tuple(s) for s in slots], f)
    else:
        baris = ",\n".join(
            f"    ({x}, {y}, {w}, {h})" for x, y, w, h in slots
        )
        isi = (
            "# Koordinat slot parkir: (x, y, lebar, tinggi)\n"
            f"# Jumlah slot: {len(slots)}\n"
            f"posList = [\n{baris}\n]\n"
        )
        with open(path, "w", encoding="utf-8") as f:
            f.write(isi)


def dialog_simpan_posisi(slots):
    """Tampilkan dialog 'Simpan sebagai'. Return path atau None."""
    if sumber["mode"] == "video" and sumber["video"]:
        folder = os.path.dirname(sumber["video"])
        nama = os.path.splitext(os.path.basename(sumber["video"]))[0] + "_posisi"
    else:
        folder = BASE_DIR
        nama = "kamera_posisi"

    root.attributes("-topmost", True)
    try:
        path = filedialog.asksaveasfilename(
            title="Simpan hasil slot parkir",
            initialdir=folder,
            initialfile=nama,
            defaultextension=".py",
            filetypes=[
                ("Python file (.py)", "*.py"),
                ("Pickle (.pkl)", "*.pkl"),
                ("All Files", "*.*")
            ]
        )
        if not path:
            return None

        simpan_file_posisi(slots, path)
        messagebox.showinfo(
            "Tersimpan",
            f"{len(slots)} slot disimpan ke:\n{path}"
        )
        return path
    finally:
        root.attributes("-topmost", False)


# ==============================
# SUMBER GAMBAR: VIDEO / KAMERA
# ==============================

def ada_sumber():
    return sumber["mode"] in ("video", "kamera")


def buka_sumber():
    """Buka video file atau kamera sesuai pilihan. Return VideoCapture."""
    if sumber["mode"] == "kamera":
        idx = sumber["kamera"]
        c = None

        # CAP_DSHOW membuat kamera di Windows terbuka lebih cepat
        if os.name == "nt":
            c = cv2.VideoCapture(idx, cv2.CAP_DSHOW)
        if c is None or not c.isOpened():
            c = cv2.VideoCapture(idx)

        if c.isOpened():
            c.set(cv2.CAP_PROP_FRAME_WIDTH, CAM_WIDTH)
            c.set(cv2.CAP_PROP_FRAME_HEIGHT, CAM_HEIGHT)
        return c

    return cv2.VideoCapture(sumber["video"])


def baca_frame_kamera(c, percobaan=10):
    """Kamera sering butuh beberapa frame pertama untuk 'pemanasan'."""
    for _ in range(percobaan):
        ok, frame = c.read()
        if ok:
            return frame
    return None


def ambil_gambar_dasar():
    """
    Gambar dasar untuk menggambar slot.
      - Video  : frame pertama.
      - Kamera : tampilan live, tekan SPASI untuk membekukan gambar.
    Return gambar, atau None kalau gagal / dibatalkan.
    """
    c = buka_sumber()
    if not c.isOpened():
        return None

    if sumber["mode"] == "video":
        ok, frame = c.read()
        c.release()
        return frame if ok else None

    win = "Kamera - ambil gambar dasar"
    hasil = None
    gagal = 0

    try:
        while True:
            ok, frame = c.read()
            if not ok:
                gagal += 1
                if gagal > 60:
                    break
                cv2.waitKey(10)
                continue
            gagal = 0

            tampil = frame.copy()
            cv2.rectangle(tampil, (0, 0), (tampil.shape[1], 34), (0, 0, 0), -1)
            cv2.putText(
                tampil,
                "Atur posisi kamera, lalu tekan SPASI untuk ambil gambar | q=batal",
                (10, 23), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 2
            )
            cv2.imshow(win, tampil)
            key = cv2.waitKey(1) & 0xFF

            if cv2.getWindowProperty(win, cv2.WND_PROP_VISIBLE) < 1:
                break
            if key == 32:                    # spasi
                hasil = frame.copy()
                break
            if key in (ord("q"), 27):
                break
    finally:
        c.release()
        cv2.destroyAllWindows()

    return hasil


# ==============================
# PILIH VIDEO
# ==============================

def pilih_video():

    file_video = filedialog.askopenfilename(
        title="Pilih Video Parkir",
        filetypes=[
            ("Video Files", "*.mp4 *.avi *.mov *.mkv"),
            ("All Files", "*.*")
        ]
    )

    if file_video:

        sumber["mode"] = "video"
        sumber["video"] = file_video
        video_path.set(file_video)
        status.set("Video berhasil dipilih!")


# ==============================
# PAKAI KAMERA (REAL-TIME)
# ==============================

def pakai_kamera():

    try:
        idx = int(kamera_idx.get())
    except Exception:
        idx = 0

    mode_lama = sumber["mode"]
    sumber["mode"] = "kamera"
    sumber["kamera"] = idx

    status.set(f"Mengecek kamera #{idx} ...")
    root.update_idletasks()

    c = buka_sumber()
    siap = c.isOpened() and baca_frame_kamera(c) is not None
    c.release()

    if not siap:
        sumber["mode"] = mode_lama
        status.set("Kamera tidak bisa dibuka.")
        messagebox.showerror(
            "Kamera tidak ditemukan",
            f"Kamera #{idx} tidak bisa dibuka.\n\n"
            "- Pastikan kamera terhubung\n"
            "- Tutup aplikasi lain yang memakai kamera (Zoom, Meet, dll)\n"
            "- Coba nomor kamera lain (0, 1, 2, ...)"
        )
        return

    video_path.set(f"Kamera #{idx} (real-time)")
    status.set("Kamera siap dipakai!")


# ==============================
# PILIH FILE POSISI PARKIR (sudah punya file)
# ==============================

def pilih_posisi():

    global posList

    file_posisi = filedialog.askopenfilename(
        title="Pilih File Posisi Parkir",
        filetypes=[
            ("Position Files", "*.py *.pkl *.pickle *.dat"),
            ("All Files", "*.*")
        ]
    )

    if file_posisi:

        try:
            posList = baca_file_posisi(file_posisi)

            posisi_path.set(file_posisi)
            status.set(
                f"Berhasil memuat {len(posList)} petak parkir!"
            )

        except Exception as e:
            messagebox.showerror(
                "Error",
                f"Gagal membaca file posisi:\n{e}"
            )


# ==============================
# ATUR SLOT PARKIR (belum punya file)
# ==============================

def mouse_handler(event, x, y, flags, params):

    if event == cv2.EVENT_LBUTTONDOWN:
        drag["start"] = (x, y)
        drag["now"] = (x, y)

    elif event == cv2.EVENT_MOUSEMOVE and drag["start"] is not None:
        drag["now"] = (x, y)

    elif event == cv2.EVENT_LBUTTONUP and drag["start"] is not None:
        x1, y1 = drag["start"]
        drag["start"] = drag["now"] = None

        left, right = sorted((x1, x))
        top, bottom = sorted((y1, y))
        w, h = right - left, bottom - top
        if w >= MIN_SIZE and h >= MIN_SIZE:
            edit_slots.append((left, top, w, h))

    elif event == cv2.EVENT_RBUTTONDOWN:
        # hapus slot paling atas (terakhir dibuat) yang berisi titik klik
        for i in range(len(edit_slots) - 1, -1, -1):
            sx, sy, sw, sh = edit_slots[i]
            if sx < x < sx + sw and sy < y < sy + sh:
                edit_slots.pop(i)
                break


def atur_slot():
    """
    Editor slot: klik kiri + tarik = gambar slot, klik kanan = hapus.
    Enter = selesai & pakai, s = simpan ke file, u = undo, r = reset,
    q / Esc = batal.
    (Mode kamera: tekan SPASI dulu untuk membekukan gambar.)
    """
    global posList, edit_slots

    if not ada_sumber():
        messagebox.showwarning(
            "Peringatan",
            "Pilih video atau kamera terlebih dahulu, "
            "lalu klik ATUR SLOT BARU!"
        )
        return

    awal = list(posList)
    if awal and messagebox.askyesno(
        "Slot sudah ada",
        f"Sudah ada {len(awal)} slot yang dimuat.\n\n"
        "Lanjut edit slot ini?\n(Pilih 'No' untuk mulai dari kosong)"
    ):
        edit_slots = awal
    else:
        edit_slots = []

    drag["start"] = drag["now"] = None
    file_tersimpan = None
    selesai = False

    win = "Atur Slot Parkir"
    root.withdraw()

    try:
        base = ambil_gambar_dasar()

        if base is None:
            messagebox.showerror(
                "Error",
                "Gambar dari video/kamera tidak bisa diambil,\n"
                "atau pengambilan gambar dibatalkan."
            )
            edit_slots = []
            return

        cv2.namedWindow(win)
        cv2.setMouseCallback(win, mouse_handler)

        while True:

            img = base.copy()

            for i, (x, y, w, h) in enumerate(edit_slots):
                cv2.rectangle(img, (x, y), (x + w, y + h), (255, 0, 255), 2)
                cv2.putText(
                    img, str(i + 1), (x + 5, y + 20),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 0, 255), 2
                )

            # pratinjau kotak yang sedang ditarik
            if drag["start"] is not None and drag["now"] is not None:
                cv2.rectangle(
                    img, drag["start"], drag["now"], (0, 255, 255), 2
                )

            cv2.rectangle(img, (0, 0), (img.shape[1], 52), (0, 0, 0), -1)
            cv2.putText(
                img,
                f"Slot: {len(edit_slots)}   Klik kiri + TARIK = gambar slot"
                " | Klik kanan = hapus",
                (10, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 255, 255), 1
            )
            cv2.putText(
                img,
                "u=undo  r=reset  s=SIMPAN FILE  Enter=SELESAI  q=batal",
                (10, 42), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 255, 255), 1
            )

            cv2.imshow(win, img)
            key = cv2.waitKey(20) & 0xFF

            # jendela ditutup lewat tombol X -> batal
            if cv2.getWindowProperty(win, cv2.WND_PROP_VISIBLE) < 1:
                break

            if key == ord("u") and edit_slots:
                edit_slots.pop()

            elif key == ord("r"):
                edit_slots.clear()

            elif key == ord("s"):
                if edit_slots:
                    hasil = dialog_simpan_posisi(edit_slots)
                    if hasil:
                        file_tersimpan = hasil
                else:
                    messagebox.showinfo(
                        "Belum ada slot", "Gambar minimal 1 slot dulu."
                    )

            elif key == 13:                      # Enter
                if edit_slots:
                    selesai = True
                    break
                messagebox.showinfo(
                    "Belum ada slot", "Gambar minimal 1 slot dulu."
                )

            elif key in (ord("q"), 27):          # q atau Esc
                break

    finally:
        cv2.destroyAllWindows()
        root.deiconify()

    if not selesai:
        edit_slots = []
        status.set("Pengaturan slot dibatalkan.")
        return

    posList = list(edit_slots)

    # tawarkan menyimpan kalau belum disimpan lewat tombol 's'
    if file_tersimpan is None and messagebox.askyesno(
        "Simpan slot?",
        f"{len(posList)} slot siap dipakai.\n\n"
        "Simpan ke file supaya bisa dipakai lagi nanti?"
    ):
        file_tersimpan = dialog_simpan_posisi(posList)

    if file_tersimpan:
        posisi_path.set(file_tersimpan)
    else:
        posisi_path.set("(slot dari editor - belum disimpan ke file)")

    status.set(f"{len(posList)} slot parkir siap dipakai!")
    edit_slots = []


# ==============================
# CEK TEMPAT PARKIR
# ==============================

def checkParkingSpace(img, imgPro):

    spaceCounter = 0
    luas_bawaan = WIDTH * HEIGHT

    for (x, y, w, h) in posList:

        imgCrop = imgPro[
            y:y + h,
            x:x + w
        ]

        if imgCrop.size == 0:
            continue

        count = cv2.countNonZero(imgCrop)

        # batas disesuaikan dengan luas slot (slot ukuran bawaan = THRESHOLD)
        batas = THRESHOLD * (w * h) / luas_bawaan

        if count < batas:

            color = (0, 255, 0)
            thickness = 5
            spaceCounter += 1

        else:

            color = (0, 0, 255)
            thickness = 2

        cv2.rectangle(
            img,
            (x, y),
            (x + w, y + h),
            color,
            thickness
        )

        cvzone.putTextRect(
            img,
            str(count),
            (x, y + h - 3),
            scale=1,
            thickness=2,
            offset=0,
            colorR=color
        )

    cvzone.putTextRect(
        img,
        f"Free: {spaceCounter}/{len(posList)}",
        (100, 50),
        scale=3,
        thickness=5,
        offset=20,
        colorR=(0, 200, 0)
    )


# ==============================
# JALANKAN DETEKSI PARKIR
# ==============================

def mulai_deteksi():

    global cap

    if not ada_sumber():
        messagebox.showwarning(
            "Peringatan",
            "Silakan pilih video atau kamera terlebih dahulu!"
        )
        return

    if not posList:
        messagebox.showwarning(
            "Peringatan",
            "Slot parkir belum ada!\n\n"
            "Klik ATUR SLOT BARU untuk membuatnya,\n"
            "atau UPLOAD FILE POSISI kalau sudah punya file."
        )
        return

    is_kamera = sumber["mode"] == "kamera"

    cap = buka_sumber()

    if not cap.isOpened():
        messagebox.showerror(
            "Error",
            "Kamera tidak dapat dibuka!" if is_kamera
            else "Video tidak dapat dibuka!"
        )
        return

    root.withdraw()
    win = "Parking Detection"

    try:

        gagal = 0
        batas_gagal = 60 if is_kamera else 2

        while True:

            # video: ulangi dari awal kalau sudah habis (kamera tidak)
            if not is_kamera and cap.get(cv2.CAP_PROP_POS_FRAMES) >= cap.get(
                cv2.CAP_PROP_FRAME_COUNT
            ):
                cap.set(cv2.CAP_PROP_POS_FRAMES, 0)

            success, img = cap.read()

            if not success:
                gagal += 1
                if gagal > batas_gagal:
                    break
                if is_kamera:
                    cv2.waitKey(10)
                else:
                    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                continue
            gagal = 0

            imgGray = cv2.cvtColor(
                img,
                cv2.COLOR_BGR2GRAY
            )

            imgBlur = cv2.GaussianBlur(
                imgGray,
                (3, 3),
                1
            )

            imgThreshold = cv2.adaptiveThreshold(
                imgBlur,
                255,
                cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                cv2.THRESH_BINARY_INV,
                25,
                16
            )

            imgMedian = cv2.medianBlur(
                imgThreshold,
                5
            )

            kernel = np.ones(
                (3, 3),
                np.uint8
            )

            imgDilate = cv2.dilate(
                imgMedian,
                kernel,
                iterations=1
            )

            checkParkingSpace(img, imgDilate)

            if is_kamera:
                cv2.circle(img, (img.shape[1] - 120, 35), 9, (0, 0, 255), -1)
                cv2.putText(
                    img, "LIVE", (img.shape[1] - 100, 44),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 0, 255), 2
                )

            cv2.imshow(
                win,
                img
            )

            if cv2.waitKey(1 if is_kamera else 10) & 0xFF == ord("q"):
                break

            # jendela ditutup lewat tombol X
            if cv2.getWindowProperty(win, cv2.WND_PROP_VISIBLE) < 1:
                break

    finally:

        cap.release()
        cv2.destroyAllWindows()
        root.deiconify()

    if is_kamera and gagal > batas_gagal:
        messagebox.showwarning(
            "Kamera terputus",
            "Gambar dari kamera berhenti masuk.\n"
            "Periksa koneksi kamera lalu coba lagi."
        )


# ==============================
# MENU UTAMA
# ==============================

def build_gui():

    global root, video_path, posisi_path, status, kamera_idx

    root = tk.Tk()

    root.title("PARKING DETECTION SYSTEM")
    root.geometry("550x680")
    root.resizable(False, False)
    root.configure(bg="#172337")

    video_path = tk.StringVar()
    posisi_path = tk.StringVar()
    kamera_idx = tk.IntVar(value=0)
    status = tk.StringVar(
        value="Pilih video / kamera, lalu atur atau upload slot parkir"
    )

    # Judul
    tk.Label(
        root,
        text="PARKING DETECTION SYSTEM",
        font=("Arial", 19, "bold"),
        bg="#172337",
        fg="white"
    ).pack(pady=18)

    tk.Label(
        root,
        text="Sistem Deteksi Slot Parkir Otomatis",
        font=("Arial", 10),
        bg="#172337",
        fg="#9fb3c8"
    ).pack(pady=2)

    # Langkah 1: sumber gambar
    tk.Label(
        root,
        text="1. Pilih sumber gambar  (video file atau kamera real-time)",
        font=("Arial", 10, "bold"),
        bg="#172337",
        fg="#9fb3c8"
    ).pack(pady=(14, 0))

    frame_sumber = tk.Frame(root, bg="#172337")
    frame_sumber.pack(pady=8)

    tk.Button(
        frame_sumber,
        text="PILIH VIDEO",
        font=("Arial", 11, "bold"),
        bg="#2196F3",
        fg="white",
        width=20,
        height=2,
        command=pilih_video
    ).grid(row=0, column=0, padx=6)

    tk.Button(
        frame_sumber,
        text="PAKAI KAMERA (LIVE)",
        font=("Arial", 11, "bold"),
        bg="#00ACC1",
        fg="white",
        width=20,
        height=2,
        command=pakai_kamera
    ).grid(row=0, column=1, padx=6)

    frame_idx = tk.Frame(root, bg="#172337")
    frame_idx.pack()

    tk.Label(
        frame_idx,
        text="No. kamera:",
        bg="#172337",
        fg="#9fb3c8"
    ).pack(side="left", padx=4)

    tk.Spinbox(
        frame_idx,
        from_=0,
        to=9,
        width=3,
        textvariable=kamera_idx,
        justify="center"
    ).pack(side="left")

    tk.Label(
        frame_idx,
        text="(0 = kamera bawaan, 1/2 = kamera USB)",
        bg="#172337",
        fg="#6f8299",
        font=("Arial", 8)
    ).pack(side="left", padx=6)

    tk.Label(
        root,
        textvariable=video_path,
        bg="#172337",
        fg="#00e676",
        wraplength=480
    ).pack(pady=(6, 0))

    # Langkah 2: slot parkir
    tk.Label(
        root,
        text="2. Slot parkir  (belum punya? atur baru | sudah punya? upload)",
        font=("Arial", 10, "bold"),
        bg="#172337",
        fg="#9fb3c8"
    ).pack(pady=(16, 0))

    frame_slot = tk.Frame(root, bg="#172337")
    frame_slot.pack(pady=8)

    tk.Button(
        frame_slot,
        text="ATUR SLOT BARU",
        font=("Arial", 11, "bold"),
        bg="#8E24AA",
        fg="white",
        width=20,
        height=2,
        command=atur_slot
    ).grid(row=0, column=0, padx=6)

    tk.Button(
        frame_slot,
        text="UPLOAD FILE POSISI",
        font=("Arial", 11, "bold"),
        bg="#FF9800",
        fg="white",
        width=20,
        height=2,
        command=pilih_posisi
    ).grid(row=0, column=1, padx=6)

    tk.Label(
        root,
        textvariable=posisi_path,
        bg="#172337",
        fg="#00e676",
        wraplength=480
    ).pack()

    # Langkah 3: mulai
    tk.Label(
        root,
        text="3. Mulai deteksi",
        font=("Arial", 10, "bold"),
        bg="#172337",
        fg="#9fb3c8"
    ).pack(pady=(16, 0))

    tk.Button(
        root,
        text="MULAI DETEKSI PARKIR",
        font=("Arial", 13, "bold"),
        bg="#00C853",
        fg="white",
        width=28,
        height=2,
        command=mulai_deteksi
    ).pack(pady=8)

    # Status
    tk.Label(
        root,
        textvariable=status,
        font=("Arial", 10),
        bg="#172337",
        fg="white",
        wraplength=480
    ).pack(pady=6)

    # Keluar
    tk.Button(
        root,
        text="KELUAR",
        font=("Arial", 10, "bold"),
        bg="#F44336",
        fg="white",
        width=15,
        command=root.destroy
    ).pack(pady=6)


if __name__ == "__main__":
    build_gui()
    root.mainloop()