import time
import threading
import keyboard
import tkinter as tk
from tkinter import scrolledtext
from PIL import ImageGrab, ImageTk
from google import genai

client = genai.Client()
MODEL_NAME = "gemini-3.5-flash-lite"

last_shift_time = 0
active_window = None


def draw_rounded_rect(canvas, x1, y1, x2, y2, r=18, **kwargs):
    points = [
        x1 + r, y1,
        x2 - r, y1,
        x2, y1,
        x2, y1 + r,
        x2, y2 - r,
        x2, y2,
        x2 - r, y2,
        x1 + r, y2,
        x1, y2,
        x1, y2 - r,
        x1, y1 + r,
        x1, y1,
    ]
    return canvas.create_polygon(points, smooth=True, **kwargs)


def open_chat_window(screenshot):
    global active_window
    if active_window is not None:
        try:
            active_window.destroy()
        except Exception:
            pass

    win = tk.Tk()
    active_window = win
    win.title("Gemini Snip")

    # Compact Landscape size (bottom-right / near center-right)
    win_w, win_h = 520, 290
    sw = win.winfo_screenwidth()
    sh = win.winfo_screenheight()
    pos_x = max(20, sw - win_w - 32)
    pos_y = max(40, sh - win_h - 72)
    win.geometry(f"{win_w}x{win_h}+{pos_x}+{pos_y}")
    win.attributes("-topmost", True)
    win.overrideredirect(True)  # Borderless for curved edges

    # Transparent outer background for rounded corners (Windows)
    TRANSPARENT_COLOR = "#010101"
    win.configure(bg=TRANSPARENT_COLOR)
    try:
        win.wm_attributes("-transparentcolor", TRANSPARENT_COLOR)
    except Exception:
        pass

    # Main rounded card canvas
    bg_canvas = tk.Canvas(
        win, width=win_w, height=win_h,
        bg=TRANSPARENT_COLOR, highlightthickness=0
    )
    bg_canvas.pack(fill=tk.BOTH, expand=True)

    # Outer Gemini-style subtle glow border + inner dark card
    draw_rounded_rect(bg_canvas, 1, 1, win_w - 1, win_h - 1, r=20, fill="#6e7bf2", outline="")
    draw_rounded_rect(bg_canvas, 3, 3, win_w - 3, win_h - 3, r=18, fill="#13161f", outline="")

    # Container inside rounded card
    card = tk.Frame(bg_canvas, bg="#13161f")
    bg_canvas.create_window(win_w // 2, win_h // 2, window=card, width=win_w - 18, height=win_h - 16)

    is_pinned = True
    last_reply = {"text": ""}
    chat_session = client.chats.create(model=MODEL_NAME)
    first_message = True

    # ---------- DRAG WINDOW SUPPORT ----------
    drag_data = {"x": 0, "y": 0}

    def start_drag(event):
        drag_data["x"] = event.x
        drag_data["y"] = event.y

    def do_drag(event):
        x = win.winfo_x() + (event.x - drag_data["x"])
        y = win.winfo_y() + (event.y - drag_data["y"])
        win.geometry(f"+{x}+{y}")

    # ---------- 1. COMPACT HEADER ----------
    header = tk.Frame(card, bg="#13161f", pady=2)
    header.pack(fill=tk.X, side=tk.TOP)
    header.bind("<ButtonPress-1>", start_drag)
    header.bind("<B1-Motion>", do_drag)

    title_lbl = tk.Label(
        header, text="✦ Gemini", bg="#13161f", fg="#a8c7fa",
        font=("Segoe UI", 10, "bold")
    )
    title_lbl.pack(side=tk.LEFT, padx=(4, 8))
    title_lbl.bind("<ButtonPress-1>", start_drag)
    title_lbl.bind("<B1-Motion>", do_drag)

    # Small inline thumbnail preview in header (saves vertical height!)
    thumb = screenshot.copy()
    thumb.thumbnail((72, 28))
    tk_thumb = ImageTk.PhotoImage(thumb)
    thumb_lbl = tk.Label(header, image=tk_thumb, bg="#222634", padx=2, pady=2)
    thumb_lbl.image = tk_thumb
    thumb_lbl.pack(side=tk.LEFT)

    # Right header controls
    def close_win():
        win.destroy()

    def new_snip():
        win.destroy()
        threading.Thread(target=open_snip_overlay, daemon=True).start()

    def toggle_pin():
        nonlocal is_pinned
        is_pinned = not is_pinned
        win.attributes("-topmost", is_pinned)
        pin_btn.config(fg="#a8c7fa" if is_pinned else "#6e7681")

    tk.Button(
        header, text="✕", command=close_win,
        bg="#13161f", fg="#8b949e", activebackground="#2b3145",
        activeforeground="white", relief=tk.FLAT,
        font=("Segoe UI", 9, "bold"), padx=6, cursor="hand2"
    ).pack(side=tk.RIGHT)

    def copy_last_reply():
        if not last_reply["text"]:
            return
        win.clipboard_clear()
        win.clipboard_append(last_reply["text"])
        copy_btn.config(text="Copied", fg="#3fb950")
        win.after(1200, lambda: copy_btn.config(text="Copy", fg="#c9d1d9"))

    copy_btn = tk.Button(
        header, text="Copy", command=copy_last_reply,
        bg="#1f2433", fg="#c9d1d9", activebackground="#2b3145",
        relief=tk.FLAT, font=("Segoe UI", 8), padx=7, pady=1, cursor="hand2"
    )
    copy_btn.pack(side=tk.RIGHT, padx=(0, 4))

    tk.Button(
        header, text="New", command=new_snip,
        bg="#1f2433", fg="#c9d1d9", activebackground="#2b3145",
        relief=tk.FLAT, font=("Segoe UI", 8), padx=7, pady=1, cursor="hand2"
    ).pack(side=tk.RIGHT, padx=(0, 4))

    pin_btn = tk.Button(
        header, text="Pin", command=toggle_pin,
        bg="#1f2433", fg="#a8c7fa", activebackground="#2b3145",
        relief=tk.FLAT, font=("Segoe UI", 8), padx=6, pady=1, cursor="hand2"
    )
    pin_btn.pack(side=tk.RIGHT, padx=(0, 4))

    # ---------- 2. BOTTOM GEMINI-STYLE PILL INPUT BAR ----------
    input_outer = tk.Frame(card, bg="#13161f", pady=4)
    input_outer.pack(fill=tk.X, side=tk.BOTTOM)

    pill_canvas = tk.Canvas(input_outer, height=40, bg="#13161f", highlightthickness=0)
    pill_canvas.pack(fill=tk.X)

    def draw_pill(event=None):
        pill_canvas.delete("bg_pill")
        w = pill_canvas.winfo_width() or (win_w - 20)
        draw_rounded_rect(pill_canvas, 1, 2, w - 1, 38, r=18, fill="#1e2230", outline="#333a4f", width=1, tags="bg_pill")
        pill_canvas.tag_lower("bg_pill")

    pill_canvas.bind("<Configure>", draw_pill)

    entry = tk.Entry(
        pill_canvas, bg="#1e2230", fg="#e6edf3",
        insertbackground="#a8c7fa", font=("Segoe UI", 10),
        relief=tk.FLAT, borderwidth=0
    )
    entry.focus()

    # ---------- 3. QUICK CHIPS (Slim inline row above input) ----------
    chips_frame = tk.Frame(card, bg="#13161f")
    chips_frame.pack(fill=tk.X, side=tk.BOTTOM, pady=(2, 2))

    status_lbl = tk.Label(
        chips_frame, text="Ready", bg="#13161f", fg="#6e7681",
        font=("Segoe UI", 8)
    )
    status_lbl.pack(side=tk.RIGHT, padx=(0, 4))

    # ---------- 4. CHAT AREA (Default laptop font: Segoe UI) ----------
    chat_area = scrolledtext.ScrolledText(
        card, wrap=tk.WORD, bg="#181b26", fg="#e6edf3",
        font=("Segoe UI", 10), state=tk.DISABLED,
        padx=10, pady=6, relief=tk.FLAT, borderwidth=0
    )
    chat_area.pack(fill=tk.BOTH, expand=True, pady=(4, 2))

    chat_area.tag_config("user_tag", foreground="#79c0ff", font=("Segoe UI", 9, "bold"))
    chat_area.tag_config("gemini_tag", foreground="#d2a8ff", font=("Segoe UI", 9, "bold"))
    chat_area.tag_config("sys_tag", foreground="#8b949e", font=("Segoe UI", 9))
    chat_area.tag_config("err_tag", foreground="#ff7b72", font=("Segoe UI", 9, "bold"))

    def append_message(role, text):
        chat_area.config(state=tk.NORMAL)
        if role == "You":
            chat_area.insert(tk.END, "You: ", "user_tag")
            chat_area.insert(tk.END, f"{text}\n\n")
        elif role == "Gemini":
            chat_area.insert(tk.END, "✦ Gemini: ", "gemini_tag")
            chat_area.insert(tk.END, f"{text}\n\n")
        elif role == "Error":
            chat_area.insert(tk.END, "Error: ", "err_tag")
            chat_area.insert(tk.END, f"{text}\n\n")
        else:
            chat_area.insert(tk.END, f"{text}\n", "sys_tag")
        chat_area.see(tk.END)
        chat_area.config(state=tk.DISABLED)

    append_message("System", "Ask anything about this screen...")

    # ---------- SEND LOGIC ----------
    def send_prompt(prompt_text):
        nonlocal first_message
        prompt = prompt_text.strip()
        if not prompt:
            return
        append_message("You", prompt)
        status_lbl.config(text="Thinking...", fg="#a8c7fa")
        send_btn.config(state=tk.DISABLED, bg="#3b4259")

        def fetch():
            nonlocal first_message
            try:
                if first_message:
                    response = chat_session.send_message([screenshot, prompt])
                    first_message = False
                else:
                    response = chat_session.send_message(prompt)
                reply = response.text or ""
                last_reply["text"] = reply
                win.after(0, lambda: append_message("Gemini", reply))
                win.after(0, lambda: status_lbl.config(text="Ready", fg="#6e7681"))
            except Exception as e:
                win.after(0, lambda: append_message("Error", str(e)))
                win.after(0, lambda: status_lbl.config(text="Error", fg="#ff7b72"))
            finally:
                win.after(0, lambda: send_btn.config(state=tk.NORMAL, bg="#4285f4"))

        threading.Thread(target=fetch, daemon=True).start()

    def on_submit(event=None):
        text = entry.get()
        entry.delete(0, tk.END)
        send_prompt(text)

    # Gemini-style circular up-arrow send button inside pill
    send_btn = tk.Button(
        pill_canvas, text="↑", command=on_submit,
        bg="#4285f4", fg="white", activebackground="#6e7bf2",
        relief=tk.FLAT, font=("Segoe UI", 11, "bold"),
        width=3, cursor="hand2", borderwidth=0
    )

    def place_pill_widgets(event=None):
        w = pill_canvas.winfo_width() or (win_w - 20)
        pill_canvas.delete("widgets")
        pill_canvas.create_window(16, 20, anchor="w", window=entry, width=max(100, w - 70), height=24, tags="widgets")
        pill_canvas.create_window(w - 22, 20, anchor="center", window=send_btn, width=28, height=26, tags="widgets")

    pill_canvas.bind("<Configure>", lambda e: (draw_pill(e), place_pill_widgets(e)))
    entry.bind("<Return>", on_submit)

    # Quick action chips
    for label, preset in [
        ("Explain", "Short aur simple bhasha mein samjhao."),
        ("Fix Error", "Error ka reason aur exact fix batao."),
        ("OCR", "Is image ka saara text nikaal kar do."),
        ("Translate", "Simple Hinglish/Hindi mein translate karo."),
    ]:
        tk.Button(
            chips_frame, text=label,
            command=lambda p=preset: send_prompt(p),
            bg="#1c2030", fg="#c9d1d9", activebackground="#2b3145",
            relief=tk.FLAT, font=("Segoe UI", 8),
            padx=7, pady=1, cursor="hand2"
        ).pack(side=tk.LEFT, padx=(0, 4))

    win.bind("<Escape>", lambda e: win.destroy())
    win.mainloop()


def open_snip_overlay():
    root = tk.Tk()
    root.attributes("-fullscreen", True)
    root.attributes("-alpha", 0.25)
    root.attributes("-topmost", True)
    root.configure(bg="#090b12")
    root.config(cursor="cross")

    canvas = tk.Canvas(root, cursor="cross", bg="#090b12", highlightthickness=0)
    canvas.pack(fill=tk.BOTH, expand=True)

    sw = root.winfo_screenwidth()
    canvas.create_text(
        sw // 2, 32,
        text="✦ Drag to select  •  Esc to cancel",
        fill="#a8c7fa", font=("Segoe UI", 10, "bold")
    )

    start_x = start_y = 0
    rect_outer = rect_mid = rect_inner = None

    def on_mouse_down(event):
        nonlocal start_x, start_y, rect_outer, rect_mid, rect_inner
        start_x, start_y = event.x, event.y
        rect_outer = canvas.create_rectangle(
            start_x, start_y, start_x, start_y, outline="#4285f4", width=6
        )
        rect_mid = canvas.create_rectangle(
            start_x, start_y, start_x, start_y, outline="#9b72cb", width=3
        )
        rect_inner = canvas.create_rectangle(
            start_x, start_y, start_x, start_y, outline="#ff7eb6", width=1
        )

    def on_mouse_drag(event):
        if rect_outer:
            canvas.coords(rect_outer, start_x, start_y, event.x, event.y)
            canvas.coords(rect_mid, start_x, start_y, event.x, event.y)
            canvas.coords(rect_inner, start_x, start_y, event.x, event.y)

    def on_mouse_up(event):
        end_x, end_y = event.x, event.y
        root.destroy()

        x1, x2 = sorted([start_x, end_x])
        y1, y2 = sorted([start_y, end_y])

        if x2 - x1 > 10 and y2 - y1 > 10:
            screenshot = ImageGrab.grab(bbox=(x1, y1, x2, y2))
            open_chat_window(screenshot)

    canvas.bind("<ButtonPress-1>", on_mouse_down)
    canvas.bind("<B1-Motion>", on_mouse_drag)
    canvas.bind("<ButtonRelease-1>", on_mouse_up)
    root.bind("<Escape>", lambda e: root.destroy())

    root.mainloop()


def on_shift_press(event):
    global last_shift_time
    now = time.time()
    if now - last_shift_time < 0.4:
        last_shift_time = 0
        threading.Thread(target=open_snip_overlay, daemon=True).start()
    else:
        last_shift_time = now


print("✦ Gemini Snip chal raha hai... 2 baar 'Shift' dabao! (Ctrl + C to stop)")
keyboard.on_press_key("shift", on_shift_press)
keyboard.wait()
