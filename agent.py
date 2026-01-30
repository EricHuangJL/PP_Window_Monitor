import asyncio
import json
import struct
import time
from io import BytesIO
import threading
import tkinter as tk # 引入 GUI 库

import mss
from PIL import Image, ImageTk # 引入 ImageTk 用于在 GUI 显示预览
import websockets
from pynput.mouse import Controller as MouseController
from pynput.keyboard import Controller as KeyboardController, Key
import argparse

from config import common_agent_args

mouse = MouseController()
keyboard = KeyboardController()

# 全局变量用于 GUI 更新
current_status = "等待连接..."
stop_event = threading.Event()

# 用于存储当前屏幕的坐标偏移量，以便鼠标点击能定位到正确的屏幕
monitor_left = 0
monitor_top = 0

def create_gui(args):
    """创建被监控端的控制窗口"""
    root = tk.Tk()
    root.title("被监控端 (Agent)")
    root.geometry("320x180")
    # 窗口置顶，防止被忽略
    root.attributes('-topmost', True)

    lbl_status = tk.Label(root, text=current_status, font=("Arial", 12))
    lbl_status.pack(pady=10)

    def on_close():
        stop_event.set()
        root.destroy()

    btn_stop = tk.Button(root, text="停止共享并退出", command=on_close, bg="#e74c3c", fg="white", font=("Arial", 10, "bold"))
    btn_stop.pack(pady=5)
    
    msg = f"目标: {args.server}\n正在捕获屏幕索引: {args.monitor}"
    lbl_info = tk.Label(root, text=msg, font=("Arial", 9), fg="#555555", justify="center")
    lbl_info.pack(side="bottom", pady=10)

    # 定时更新 UI
    def update_ui():
        if stop_event.is_set():
            root.destroy()
            return
        lbl_status.config(text=current_status)
        root.after(500, update_ui)

    root.protocol("WM_DELETE_WINDOW", on_close)
    update_ui()
    root.mainloop()

def encode_frame(monitor_idx=1, scale=0.6, quality=70):
    global monitor_left, monitor_top
    
    with mss.mss() as sct:
        # mss monitors[0] 是所有屏幕拼接
        # monitors[1] 是主屏，monitors[2] 是副屏...
        if monitor_idx >= len(sct.monitors):
            # 如果指定的屏幕索引不存在，回退到主屏
            monitor_idx = 1
        
        monitor_info = sct.monitors[monitor_idx]
        monitor_left = monitor_info["left"]
        monitor_top = monitor_info["top"]
        
        shot = sct.grab(monitor_info)
        img = Image.frombytes("RGB", shot.size, shot.rgb)
        
        if scale != 1.0:
            w, h = img.size
            img = img.resize((int(w * scale), int(h * scale)), Image.Resampling.BILINEAR)
            
        buf = BytesIO()
        img.save(buf, format="JPEG", quality=quality, optimize=True)
        return buf.getvalue(), img.size

async def send_frames(ws, monitor_idx, fps, scale, quality, show_stats):
    global current_status
    min_interval = 1.0 / fps
    frame_count = 0
    start_ts = time.time()
    
    current_status = f"正在监控中 (屏幕 {monitor_idx})..."
    
    while not stop_event.is_set():
        t0 = time.time()
        try:
            # 传递 monitor_idx
            frame_bytes, (w, h) = encode_frame(monitor_idx=monitor_idx, scale=scale, quality=quality)
            
            header = {
                "type": "frame",
                "w": w,
                "h": h,
                "quality": quality,
                "ts": time.time_ns(),
            }
            header_bin = json.dumps(header).encode("utf-8")
            packet = struct.pack("!I", len(header_bin)) + header_bin + frame_bytes
            
            await ws.send(packet)
            frame_count += 1
            
            if show_stats and frame_count % 50 == 0:
                elapsed = time.time() - start_ts
                print(f"[agent] sent {frame_count} frames, avg fps={frame_count/elapsed:.2f}")
            
            # 控制帧率
            elapsed_frame = time.time() - t0
            await asyncio.sleep(max(0, min_interval - elapsed_frame))
            
        except websockets.exceptions.ConnectionClosed:
            current_status = "连接已断开"
            print("连接断开")
            break
        except Exception as e:
            print(f"发送数据错误: {e}")
            break

def apply_mouse(event):
    et = event.get("et")
    
    # 简单的异常保护
    try:
        if et == "move":
            # 这里的 x, y 是 viewer 发来的，相对于监控画面的坐标
            # 我们需要加上当前被监控屏幕的偏移量 (monitor_left, monitor_top)
            # 才能映射到全局坐标系
            x, y = event["x"], event["y"]
            mouse.position = (x + monitor_left, y + monitor_top)
            
        elif et == "click":
            button = event["button"]
            pressed = event["pressed"]
            x, y = event["x"], event["y"]
            
            # 确保点击前位置同步
            mouse.position = (x + monitor_left, y + monitor_top)
            
            from pynput.mouse import Button
            btn = Button.left if button == "left" else Button.right
            if pressed:
                mouse.press(btn)
            else:
                mouse.release(btn)
                
        elif et == "scroll":
            dx, dy = event["dx"], event["dy"]
            mouse.scroll(dx, dy)
            
    except Exception as e:
        # 偶尔的鼠标错误不应崩溃程序
        pass

def apply_keyboard(event):
    try:
        et = event.get("et")
        if et != "key": return
        
        key_val = event.get("key")
        pressed = event.get("pressed", True)
        
        key_map = {
            "esc": Key.esc, "shift": Key.shift, "ctrl": Key.ctrl,
            "alt": Key.alt, "tab": Key.tab, "enter": Key.enter, "backspace": Key.backspace,
            "space": Key.space, "up": Key.up, "down": Key.down, "left": Key.left, "right": Key.right,
            "delete": Key.delete, "cmd": Key.cmd
        }
        
        # 优先使用特殊键映射，否则使用字符
        key_obj = key_map.get(key_val)
        if key_obj is None:
            # 如果是普通字符（如 'a', '1'），只取第一个字符
            if len(key_val) == 1:
                key_obj = key_val
            else:
                # 未知特殊按键，忽略或记录
                return

        if pressed:
            keyboard.press(key_obj)
        else:
            keyboard.release(key_obj)
    except Exception as e:
        pass

async def handle_controls(ws):
    """接收来自 Viewer 的控制指令"""
    try:
        async for msg in ws:
            if stop_event.is_set(): break
            
            # 忽略二进制视频流（虽然通常 agent 只发视频不收视频，但以防万一）
            if isinstance(msg, bytes): continue
            
            try:
                data = json.loads(msg)
            except Exception: continue
            
            if data.get("type") == "mouse":
                apply_mouse(data)
            elif data.get("type") == "keyboard":
                apply_keyboard(data)
                
    except Exception as e:
        print(f"控制指令处理中断: {e}")

async def agent_logic(args):
    """网络逻辑主循环"""
    global current_status
    while not stop_event.is_set():
        current_status = "正在尝试连接..."
        try:
            async with websockets.connect(args.server, max_size=None) as ws:
                current_status = f"已连接至 {args.server}"
                
                # 启动发送视频任务
                sender = asyncio.create_task(
                    send_frames(ws, args.monitor, args.fps, args.scale, args.quality, args.show_stats)
                )
                # 启动接收控制任务
                receiver = asyncio.create_task(handle_controls(ws))
                
                # 等待任何一个任务失败或 GUI 关闭
                done, pending = await asyncio.wait(
                    [sender, receiver], return_when=asyncio.FIRST_EXCEPTION
                )
                
                for task in pending: 
                    task.cancel()
                    
        except (OSError, asyncio.TimeoutError):
            current_status = "连接失败，3秒后重试..."
            await asyncio.sleep(3)
        except Exception as e:
            print(f"Agent 异常: {e}")
            await asyncio.sleep(3)

def main():
    parser = argparse.ArgumentParser()
    common_agent_args(parser)
    
    # 新增参数：指定屏幕索引
    parser.add_argument("--monitor", type=int, default=1, help="选择要监控的屏幕编号 (1=主屏, 2=副屏...)")
    
    args = parser.parse_args()

    # 启动网络线程
    t = threading.Thread(target=lambda: asyncio.run(agent_logic(args)), daemon=True)
    t.start()

    # 主线程运行 GUI
    create_gui(args)

if __name__ == "__main__":
    main()