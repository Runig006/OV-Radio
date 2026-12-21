import asyncio
from pathlib import Path

import av
from av.audio.stream import AudioStream
from av.filter import Graph

# EBU R128 with the true peak; every frame out of the filter carries what was measured up to it
METER_FILTER = "ebur128"
METER_ARGS = "metadata=1:peak=true"

# What the filter writes in the frames: the integrated loudness in LUFS and the highest true peak so far, linear
INTEGRATED_KEY = "lavfi.r128.I"
TRUE_PEAK_KEY = "lavfi.r128.true_peak"

# The filter gives this when everything was under its gate: silence, it has no loudness
SILENCE_LUFS = -70.0


class LoudnessMeter:
    # The loudness of a whole file the way EBU R128 measures it, decoded by FFmpeg

    async def measure(self, path: Path) -> tuple[float, float] | None:
        # Blocking work of FFmpeg, off the event loop
        return await asyncio.to_thread(self.measure_sync, path)

    def measure_sync(self, path: Path) -> tuple[float, float] | None:
        # The integrated loudness and the true peak; None when the file is silence
        measured: dict[str, str] = {}
        with av.open(str(path)) as source:
            stream = source.streams.audio[0]
            graph = self.build_graph(stream)
            for frame in source.decode(stream):
                graph.push(frame)
                self.read_pulled(graph, measured)
            graph.push(None)
            self.read_pulled(graph, measured)

        if INTEGRATED_KEY not in measured:
            raise ValueError(f"FFmpeg measured no loudness in {path.name}")
        integrated = float(measured[INTEGRATED_KEY])
        if integrated <= SILENCE_LUFS:
            return None
        peak = float(measured[TRUE_PEAK_KEY])
        return integrated, peak

    def build_graph(self, stream: AudioStream) -> Graph:
        graph = Graph()
        source = graph.add_abuffer(template=stream)
        meter = graph.add(METER_FILTER, METER_ARGS)
        sink = graph.add("abuffersink")
        source.link_to(meter)
        meter.link_to(sink)
        graph.configure()
        return graph

    def read_pulled(self, graph: Graph, measured: dict[str, str]) -> None:
        # Every frame the graph has ready leaves its measure, the last one wins; it asks for more (BlockingIOError) or
        # has ended (EOFError)
        while True:
            try:
                frame = graph.pull()
            except (BlockingIOError, EOFError):
                return
            if INTEGRATED_KEY in frame.metadata:
                measured.update(frame.metadata)
