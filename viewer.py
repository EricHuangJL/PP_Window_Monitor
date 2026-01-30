import sys
# 1. 启动立即打印，检测解释器是否工作
print(">>> [DEBUG] 正在启动 viewer.py...", flush=True)

try:
    import asyncio
    import json
    import struct
    import argparse
    
    # 2. 检测第三方库是否安装
    print(">>> [DEBUG] 正在导入依赖库...", flush=True)
    import cv2
    import numpy as np
    import websockets
    from pynput import keyboard, mouse
    from config import common_viewer_args
    print(">>> [DEBUG] 依赖库导入成功！", flush=True)

except ImportError as e:
    print(f"\n!!! [错误] 缺少必要的库: {e}")
    print("请运行: python -m pip install websockets mss pillow opencv-python pynput numpy")
    sys.exit(1)
except Exception as e:
    print(f"\n!!! [错误] 发生未知异常: {e}")
    sys.exit(1)

def decode_packet(packet: bytes):
    if len(packet) < 4:
        return None, None, None
    (hlen,) = struct.unpack("!I", packet[:4])
    header_bytes = packet[4:4+hlen]
    frame_bytes = packet[4+hlen:]
    header = json.loads(header_bytes.decode("utf-8"))
    return header, frame_bytes, header.get("type")

async def screen_server(host, port, window_name):
    clients = set()

    async def handler(ws):
        print(f"[viewer] 新连接: {ws.remote_address}")
        clients.add(ws)
        ctrl_task = asyncio.create_task(capture_controls(ws))
        
        # 创建一个黑色背景的等待图片
        blank_image = np.zeros((600, 800, 3), np.uint8)
        cv2.putText(blank_image, "Waiting for video...", (50, 300), 
                    cv2.FONT_HERSHEY_SIMPLEX, 1, (255, 255, 255), 2)
        cv2.imshow(window_name, blank_image)
        cv2.waitKey(1)

        try:
            async for message in ws:
                if isinstance(message, bytes):
                    header, frame_bytes, tp = decode_packet(message)
                    if tp == "frame":
                        np_arr = np.frombuffer(frame_bytes, dtype=np.uint8)
                        img = cv2.imdecode(np_arr, cv2.IMREAD_COLOR)
                        if img is not None:
                            # === 新增代码：添加边框 ===
                            # 给画面添加 5px 的绿色边框 (BGR: 0, 255, 0)
                            img = cv2.copyMakeBorder(
                                img, 
                                5, 5, 5, 5, 
                                cv2.BORDER_CONSTANT, 
                                value=[0, 255, 0]
                            )
                            # ========================

                            cv2.imshow(window_name, img)
                            key = cv2.waitKey(1) & 0xFF
                            if key == 27:  # Esc
                                await ws.close()
                                break
        except websockets.exceptions.ConnectionClosed:
            pass
        except Exception as e:
            print(f"[viewer] 连接异常: {e}")
        finally:
            ctrl_task.cancel()
            clients.discard(ws)
            print("[viewer] 客户端断开")
            cv2.destroyAllWindows()

    print(f">>> [DEBUG] 准备启动 WebSocket 服务器在 {host}:{port}...")
    try:
        async with websockets.serve(handler, host, port, max_size=None):
            print(f"[viewer] 服务已启动！监听地址: ws://{host}:{port}")
            print("[viewer] 等待 Agent 连接...")
            await asyncio.Future()  # run forever
    except OSError as e:
        print(f"\n!!! [错误] 端口绑定失败: {e}")
        print("可能是端口被占用，请尝试更换端口，例如: --port 8766")

# 捕获本地输入，转发给 agent
async def capture_controls(ws):
    loop = asyncio.get_event_loop()
    
    # 增加开关，按住 Ctrl 键才发送鼠标命令，避免死循环
    controller_active = False

    def on_move(x, y):
        if not controller_active: return
        asyncio.run_coroutine_threadsafe(
            ws.send(json.dumps({"type": "mouse", "et": "move", "x": x, "y": y})), loop
        )

    def on_click(x, y, button, pressed):
        if not controller_active: return
        asyncio.run_coroutine_threadsafe(
            ws.send(json.dumps({
                "type": "mouse", "et": "click",
                "button": "left" if button == mouse.Button.left else "right",
                "pressed": pressed, "x": x, "y": y
            })), loop
        )

    def on_scroll(x, y, dx, dy):
        if not controller_active: return
        asyncio.run_coroutine_threadsafe(
            ws.send(json.dumps({
                "type": "mouse", "et": "scroll",
                "dx": dx, "dy": dy
            })), loop
        )

    def on_press(key):
        nonlocal controller_active
        # 左ctrl或右ctrl激活控制
        if key == keyboard.Key.ctrl_l or key == keyboard.Key.ctrl_r:
            controller_active = True
        
        # 只在激活时发送按键，或者是激活键本身
        asyncio.run_coroutine_threadsafe(
            ws.send(json.dumps({
                "type": "keyboard", "et": "key", "key": key_to_str(key), "pressed": True
            })), loop
        )

    def on_release(key):
        nonlocal controller_active
        if key == keyboard.Key.ctrl_l or key == keyboard.Key.ctrl_r:
            controller_active = False

        asyncio.run_coroutine_threadsafe(
            ws.send(json.dumps({
                "type": "keyboard", "et": "key", "key": key_to_str(key), "pressed": False
            })), loop
        )
        if key == keyboard.Key.esc:
            # 不要关闭服务器，只打印提示
            pass

    def key_to_str(k):
        if isinstance(k, keyboard.Key):
            return k.name
        try:
            return k.char
        except Exception:
            return str(k)

    # 这里的 Listener 是线程阻塞的，但不影响 asyncio 主循环
    m_listener = mouse.Listener(on_move=on_move, on_click=on_click, on_scroll=on_scroll)
    k_listener = keyboard.Listener(on_press=on_press, on_release=on_release)
    m_listener.start()
    k_listener.start()

    try:
        while True:
            await asyncio.sleep(1)
    finally:
        m_listener.stop()
        k_listener.stop()

def main():
    print(">>> [DEBUG] 进入主函数...", flush=True)
    parser = argparse.ArgumentParser()
    common_viewer_args(parser)
    args = parser.parse_args()
    
    try:
        asyncio.run(screen_server(args.host, args.port, args.window))
    except KeyboardInterrupt:
        print("\n[viewer] 用户手动停止")

if __name__ == "__main__":
    main()