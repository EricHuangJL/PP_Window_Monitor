import argparse

def common_agent_args(parser: argparse.ArgumentParser):
    parser.add_argument("--server", required=True, help="ws://<viewer_ip>:port")
    parser.add_argument("--scale", type=float, default=0.6, help="画面缩放比例 (0~1)")
    parser.add_argument("--fps", type=int, default=144, help="帧率")
    parser.add_argument("--quality", type=int, default=95, help="JPEG 质量 (1-95)")
    parser.add_argument("--show-stats", action="store_true", help="打印帧率等统计")
    return parser

def common_viewer_args(parser: argparse.ArgumentParser):
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--window", default="LAN Remote Viewer")
    return parser