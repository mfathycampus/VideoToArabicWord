"""تغطية خطوات الشاشة: لا مشهد طويل بلقطة واحدة."""
from config.settings import SceneDetectionConfig
from video.scene_detector import SceneDetector, _Sample


def _samples(duration, peaks):
    out = []
    t = 0.0
    while t <= duration:
        score = peaks.get(int(t), 0.001)
        out.append(_Sample(timestamp=t, score=score))
        t += 10.0
    return out


def test_long_screen_scene_is_split_at_strongest_local_change():
    # شرح نظام 17 دقيقة: تغيّرات صغيرة تحت عتبة القطع (0.045)
    peaks = {150: 0.03, 320: 0.04, 500: 0.025, 700: 0.035, 900: 0.02}
    det = SceneDetector(SceneDetectionConfig())
    scenes = det._build_scenes(_samples(1020, peaks), 1020.0, 0.0)
    assert len(scenes) >= 5
    assert all(s.end - s.start <= 200 for s in scenes)


def test_short_video_unchanged():
    det = SceneDetector(SceneDetectionConfig())
    scenes = det._build_scenes(_samples(120, {}), 120.0, 0.0)
    assert len(scenes) == 1


def test_coverage_window_can_be_widened():
    cfg = SceneDetectionConfig(max_scene_seconds=600.0)
    det = SceneDetector(cfg)
    scenes = det._build_scenes(_samples(1020, {500: 0.03}), 1020.0, 0.0)
    assert len(scenes) == 2
