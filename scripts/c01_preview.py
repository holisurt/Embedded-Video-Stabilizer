"""Loopback-only C01 preview with a single latest frame and one browser stream."""

from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Event, Lock, Thread

import cv2

from embedded_video_stabilizer.capture import CameraFrame

PAGE = b"""<!doctype html><meta charset=utf-8><title>C01 live preview</title>
<style>body{margin:0;background:#111;display:grid;place-items:center;height:100vh}
img{max-width:100vw;max-height:100vh;object-fit:contain}</style>
<img src="/stream.mjpg" alt="Live camera preview">"""


class Preview:
    def __init__(self, port: int):
        self.port = port
        self.closed = Event()
        self.lock = Lock()
        self.latest: CameraFrame | None = None
        self.cue = ""

    def publish(self, frame: CameraFrame) -> None:
        with self.lock:
            self.latest = frame

    def set_cue(self, cue: str) -> None:
        with self.lock:
            self.cue = cue

    def jpeg(self, previous_id: int) -> tuple[int, bytes] | None:
        with self.lock:
            frame, cue = self.latest, self.cue
        if frame is None or frame.frame_id == previous_id:
            return None
        image = frame.pixels[:, :, :3].copy()
        height, width = image.shape[:2]
        for x in (0, round(.85 * width)):
            for y in (0, round(.82 * height)):
                cv2.rectangle(image, (x, y), (min(width-1, x+round(.15*width)),
                                              min(height-1, y+round(.18*height))), (0, 255, 0), 2)
        cv2.rectangle(image, (0, 0), (width-1, 29), (0, 0, 0), -1)
        cv2.putText(image, cue, (8, 21), cv2.FONT_HERSHEY_SIMPLEX, .50, (255, 255, 255), 1, cv2.LINE_AA)
        ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 75])
        if not ok:
            return None
        return frame.frame_id, encoded.tobytes()

    def __enter__(self):
        preview = self

        class Handler(BaseHTTPRequestHandler):
            def setup(self):
                self.request.settimeout(1)
                super().setup()

            def log_message(self, *_args):
                pass

            def do_GET(self):
                try:
                    if self.path == "/":
                        self.send_response(200)
                        self.send_header("Content-Type", "text/html; charset=utf-8")
                        self.send_header("Content-Length", str(len(PAGE)))
                        self.end_headers()
                        self.wfile.write(PAGE)
                    elif self.path == "/stream.mjpg":
                        self.stream()
                    else:
                        self.send_error(404)
                except OSError:
                    # Disconnects and blocked writes terminate only this client.
                    pass

            def stream(self):
                self.send_response(200)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                previous = -1
                while not preview.closed.is_set():
                    item = preview.jpeg(previous)
                    if item is not None:
                        previous, jpeg = item
                        self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                                         + str(len(jpeg)).encode() + b"\r\n\r\n" + jpeg + b"\r\n")
                    preview.closed.wait(.1)

        self.server = HTTPServer(("127.0.0.1", self.port), Handler)
        self.worker = Thread(target=self.server.serve_forever, kwargs={"poll_interval": .1})
        self.worker.start()
        return self

    def __exit__(self, *_exc):
        self.closed.set()
        self.server.shutdown()
        self.worker.join()
        self.server.server_close()
