"""
Example 1: Understanding the Basic Pipeline Concept

This example shows the fundamental idea of a Pipecat pipeline:
data flows through processors in sequence.

Run: uv run examples/example_01_basic_pipeline.py
"""

from pipecat.pipeline.pipeline import Pipeline
from pipecat.processors.frame_processor import FrameProcessor
from pipecat.frames.frames import TextFrame, Frame


# A simple processor that prints text frames
class PrintProcessor(FrameProcessor):
    """A processor that receives frames and prints them."""
    
    async def process_frame(self, frame: Frame, direction: str):
        if isinstance(frame, TextFrame):
            print(f"[PrintProcessor] Received: {frame.text}")
        
        # Pass the frame to the next processor
        await self.push_frame(frame, direction)


# A simple processor that transforms text
class TransformProcessor(FrameProcessor):
    """A processor that transforms text to uppercase."""
    
    async def process_frame(self, frame: Frame, direction: str):
        if isinstance(frame, TextFrame):
            # Transform the text
            original = frame.text
            transformed = TextFrame(text=original.upper())
            print(f"[TransformProcessor] {original} -> {transformed.text}")
            # Send transformed frame forward
            await self.push_frame(transformed, direction)
        else:
            # Pass other frames through unchanged
            await self.push_frame(frame, direction)


# A simple processor that adds a suffix
class SuffixProcessor(FrameProcessor):
    """A processor that adds a suffix to text."""
    
    async def process_frame(self, frame: Frame, direction: str):
        if isinstance(frame, TextFrame):
            modified = TextFrame(text=f"{frame.text}!!!")
            print(f"[SuffixProcessor] Added suffix: {modified.text}")
            await self.push_frame(modified, direction)
        else:
            await self.push_frame(frame, direction)


async def main():
    print("=" * 60)
    print("Example 1: Basic Pipeline Concept")
    print("=" * 60)
    print("\nThis demonstrates how data flows through processors:")
    print("  Input: 'hello world'")
    print("  Pipeline: Print -> Transform -> Suffix -> Print")
    print()
    
    # Create processors
    print_proc = PrintProcessor()
    transform_proc = TransformProcessor()
    suffix_proc = SuffixProcessor()
    final_print = PrintProcessor()
    
    # Create pipeline: data flows from first to last
    pipeline = Pipeline([
        print_proc,      # First: prints input
        transform_proc,  # Second: transforms to uppercase
        suffix_proc,     # Third: adds suffix
        final_print,     # Fourth: prints final result
    ])
    
    # Send a text frame through the pipeline
    print("\n>>> Sending 'hello world' through pipeline\n")
    await pipeline.process_frame(TextFrame(text="hello world"), "forward")
    
    print("\n" + "=" * 60)
    print("Key Takeaway:")
    print("- Frames flow sequentially through processors")
    print("- Each processor can read, transform, or pass through data")
    print("- This is the foundation of Pipecat!")
    print("=" * 60)


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())

