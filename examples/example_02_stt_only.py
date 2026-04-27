"""
Example 2: Speech-to-Text (STT) Basics

This example shows how to convert speech to text using Deepgram.
You'll need: DEEPGRAM_API_KEY in your .env file

Run: uv run examples/example_02_stt_only.py
"""

import os
import asyncio
from dotenv import load_dotenv
from pipecat.services.deepgram.stt import DeepgramSTTService
from pipecat.pipeline.pipeline import Pipeline
from pipecat.processors.frame_processor import FrameProcessor
from pipecat.frames.frames import TextFrame, Frame, AudioRawFrame


# Load environment variables
load_dotenv()


# Processor to print transcribed text
class TranscriptionPrinter(FrameProcessor):
    """Prints text frames that come from STT."""
    
    async def process_frame(self, frame: Frame, direction: str):
        if isinstance(frame, TextFrame):
            print(f"\n>>> TRANSCRIBED: {frame.text}")
            print(f"    (User ID: {frame.user_id if hasattr(frame, 'user_id') else 'N/A'})")
        await self.push_frame(frame, direction)


async def main():
    print("=" * 60)
    print("Example 2: Speech-to-Text (STT) with Deepgram")
    print("=" * 60)
    
    api_key = os.getenv("DEEPGRAM_API_KEY")
    if not api_key:
        print("\nERROR: DEEPGRAM_API_KEY not found in .env file")
        print("Please add: DEEPGRAM_API_KEY=your_key_here")
        return
    
    print("\nInitializing Deepgram STT service...")
    
    # Create STT service
    stt = DeepgramSTTService(api_key=api_key)
    
    # Create pipeline with just STT and printer
    pipeline = Pipeline([
        stt,                    # Converts audio -> text
        TranscriptionPrinter(), # Prints the transcribed text
    ])
    
    print("\n" + "=" * 60)
    print("How STT Works:")
    print("=" * 60)
    print("1. Audio frames (raw audio data) come in")
    print("2. Deepgram STT processes the audio")
    print("3. TextFrame objects are created with transcribed text")
    print("4. Text frames flow to next processor")
    print()
    print("In a real bot:")
    print("  Audio -> STT -> Text -> LLM -> Response")
    print()
    print("Note: This example demonstrates the concept.")
    print("Full audio processing requires a transport (see example 05)")
    print("=" * 60)
    
    # In a real scenario, you'd connect audio input here
    # For now, we're just showing the setup
    print("\nSTT service is ready!")
    print("In a complete bot, audio would flow through this pipeline.")


if __name__ == "__main__":
    asyncio.run(main())

