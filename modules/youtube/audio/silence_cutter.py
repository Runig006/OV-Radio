import asyncio
from pathlib import Path

import av
from av.audio.stream import AudioStream
from av.container import OutputContainer
from av.filter import Graph

# The cut audio is kept lossless: the file service encodes it to Opus once, as it does with every download
CUT_SUFFIX = ".cut.flac"

# Below this level the audio counts as silence
SILENCE_THRESHOLD = "-50dB"

# The silence at the start goes, the audio turns round so the silence of the end is at the start too, and goes, then it
# turns round again: a silence in the middle of the song stays. areverse holds the whole song in memory
SILENCE_FILTERS = (
    ("silenceremove", f"start_periods=1:start_threshold={SILENCE_THRESHOLD}"),
    ("areverse", ""),
    ("silenceremove", f"start_periods=1:start_threshold={SILENCE_THRESHOLD}"),
    ("areverse", ""),
)


class SilenceCutter:
    # The silence at the start and at the end of a downloaded file goes away (the end card of a video, say); the result is
    # FLAC beside it

    async def cut(self, path: Path) -> Path:
        # Blocking work of FFmpeg, off the event loop
        return await asyncio.to_thread(self.cut_sync, path)

    def cut_sync(self, path: Path) -> Path:
        # Result beside the input, which goes once the result is complete
        cut = path.with_name(path.stem + CUT_SUFFIX)
        try:
            with av.open(str(path)) as source, av.open(str(cut), mode="w", format="flac") as target:
                stream = source.streams.audio[0]
                graph = self.build_graph(stream)
                output = self.add_output(stream, target)
                for frame in source.decode(stream):
                    graph.push(frame)
                    self.encode_pulled(graph, output, target)
                graph.push(None)
                self.encode_pulled(graph, output, target)

                # Flush the encoder
                for packet in output.encode(None):
                    target.mux(packet)
        except BaseException:
            cut.unlink(missing_ok=True)
            raise
        path.unlink()
        return cut

    def build_graph(self, stream: AudioStream) -> Graph:
        graph = Graph()
        nodes = [graph.add_abuffer(template=stream)]
        for name, args in SILENCE_FILTERS:
            nodes.append(graph.add(name, args))
        nodes.append(graph.add("abuffersink"))
        for node, next_node in zip(nodes, nodes[1:]):
            node.link_to(next_node)
        graph.configure()
        return graph

    def add_output(self, stream: AudioStream, target: OutputContainer) -> AudioStream:
        # The rate and the channels of the download
        return target.add_stream("flac", rate=stream.codec_context.sample_rate, layout=stream.codec_context.layout)

    def encode_pulled(self, graph: Graph, output: AudioStream, target: OutputContainer) -> None:
        # Every frame the graph has ready; it asks for more (BlockingIOError) or has ended (EOFError)
        while True:
            try:
                frame = graph.pull()
            except (BlockingIOError, EOFError):
                return
            frame.pts = None
            for packet in output.encode(frame):
                target.mux(packet)
