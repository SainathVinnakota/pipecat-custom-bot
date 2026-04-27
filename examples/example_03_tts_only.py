"""
Example 3: Text-to-Speech (TTS) Basics

This example shows how to convert text to speech using Cartesia.
You'll need: CARTESIA_API_KEY in your .env file

Run: uv run examples/example_03_tts_only.py
"""

import os
import asyncio
from dotenv import load_dotenv
from pipecat.services.cartesia.tts import CartesiaTTSService
from pipecat.pipeline.pipeline import Pipeline
from pipecat.processors.frame_processor import FrameProcessor
from pipecat.frames.frames import TextFrame, Frame, AudioRawFrame


# Load environment variables
load_dotenv()


# Processor to print when TTS generates audio
class AudioLogger(FrameProcessor):
    """Logs when audio frames are generated."""
    
    async def process_frame(self, frame: Frame, direction: str):
        if isinstance(frame, TextFrame):
            print(f"\n>>> INPUT TEXT: {frame.text}")
            print(f"    (Sending to TTS...)")
        elif isinstance(frame, AudioRawFrame):
            # Audio frames contain raw audio data
            audio_length = len(frame.audio) if hasattr(frame.audio, '__len__') else 'unknown'
            print(f"    [AUDIO GENERATED] - {audio_length} bytes of audio data")
            print(f"    (This would be played as speech in a real bot)")
        
        await self.push_frame(frame, direction)


async def main():
    print("=" * 60)
    print("Example 3: Text-to-Speech (TTS) with Cartesia")
    print("=" * 60)
    
    api_key = os.getenv("CARTESIA_API_KEY")
    if not api_key:
        print("\nERROR: CARTESIA_API_KEY not found in .env file")
        print("Please add: CARTESIA_API_KEY=your_key_here")
        return
    
    print("\nInitializing Cartesia TTS service...")
    
    # Create TTS service
    # You can choose different voices - see Cartesia docs for options
    tts = CartesiaTTSService(
        api_key=api_key,
        voice_id="71a7ad14-091c-4e8e-a314-022ece01c121",  # British Reading Lady
    )
    
    # Create pipeline
    pipeline = Pipeline([
        tts,           # Converts text -> audio
        AudioLogger(), # Logs the audio output
    ])
    
    print("\n" + "=" * 60)
    print("How TTS Works:")
    print("=" * 60)
    print("1. TextFrame objects come in (text to speak)")
    print("2. Cartesia TTS converts text to audio")
    print("3. AudioRawFrame objects are created with audio data")
    print("4. Audio frames flow to output (speakers)")
    print()
    print("In a real bot:")
    print("  LLM Response -> Text -> TTS -> Audio -> Speakers")
    print()
    print("Note: This example demonstrates the concept.")
    print("Full audio playback requires a transport (see example 05)")
    print("=" * 60)
    
    # Simulate sending text through the pipeline
    print("\n>>> Simulating: Sending 'Hello, this is a test.' to TTS")
    await pipeline.process_frame(TextFrame(text="Hello, this is a test."), "forward")
    
    print("\nTTS service is ready!")
    print("In a complete bot, LLM responses would flow through this.")


if __name__ == "__main__":
    asyncio.run(main())

