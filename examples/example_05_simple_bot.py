"""
Example 5: Putting It All Together - Simple Voice Bot

This is a simplified version of the main bot.py that combines:
- STT (Speech-to-Text)
- LLM (Large Language Model)
- TTS (Text-to-Speech)
- VAD (Voice Activity Detection)
- Context Management

This example uses WebRTC transport which works locally.

Run: uv run examples/example_05_simple_bot.py --transport webrtc
"""

import os
from dotenv import load_dotenv
from loguru import logger

from pipecat.frames.frames import LLMRunFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair
from pipecat.processors.frameworks.rtvi import RTVIConfig, RTVIObserver, RTVIProcessor
from pipecat.runner.utils import create_transport
from pipecat.runner.types import RunnerArguments
from pipecat.services.cartesia.tts import CartesiaTTSService
from pipecat.services.deepgram.stt import DeepgramSTTService
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.transports.base_transport import TransportParams
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3


load_dotenv()


async def run_simple_bot(transport, runner_args: RunnerArguments):
    """Main bot function - sets up and runs the pipeline."""
    
    logger.info("Setting up services...")
    
    # 1. STT Service - Converts speech to text
    stt = DeepgramSTTService(api_key=os.getenv("DEEPGRAM_API_KEY"))
    
    # 2. TTS Service - Converts text to speech
    tts = CartesiaTTSService(
        api_key=os.getenv("CARTESIA_API_KEY"),
        voice_id="71a7ad14-091c-4e8e-a314-022ece01c121",
    )
    
    # 3. LLM Service - Generates intelligent responses
    llm = OpenAILLMService(api_key=os.getenv("OPENAI_API_KEY"))
    
    # 4. Context - Maintains conversation history
    messages = [
        {
            "role": "system",
            "content": "You are a friendly AI assistant. Keep responses brief and conversational.",
        },
    ]
    context = LLMContext(messages)
    context_aggregator = LLMContextAggregatorPair(context)
    
    # 5. RTVI Processor - Real-Time Voice Interface
    rtvi = RTVIProcessor(config=RTVIConfig(config=[]))
    
    # 6. THE PIPELINE - This is where the magic happens!
    # Data flows from top to bottom:
    pipeline = Pipeline([
        transport.input(),           # Step 1: Audio comes in (your voice)
        rtvi,                        # Step 2: RTVI processes audio stream
        stt,                         # Step 3: Speech → Text
        context_aggregator.user(),   # Step 4: Add your text to conversation
        llm,                         # Step 5: Generate AI response (the "brain")
        tts,                         # Step 6: Text → Speech
        transport.output(),          # Step 7: Audio goes out (bot's voice)
        context_aggregator.assistant(), # Step 8: Save bot's response to history
    ])
    
    # 7. Task - Wraps the pipeline for execution
    task = PipelineTask(
        pipeline,
        params=PipelineParams(
            enable_metrics=True,
            enable_usage_metrics=True,
        ),
        observers=[RTVIObserver(rtvi)],
    )
    
    # 8. Event Handlers - What happens when events occur
    
    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        """When you connect, the bot greets you."""
        logger.info("Client connected - sending greeting")
        messages.append({"role": "system", "content": "Greet the user warmly."})
        await task.queue_frames([LLMRunFrame()])
    
    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        """When you disconnect, cleanup."""
        logger.info("Client disconnected")
        await task.cancel()
    
    # 9. Runner - Executes the pipeline
    runner = PipelineRunner(handle_sigint=runner_args.handle_sigint)
    await runner.run(task)


async def bot(runner_args: RunnerArguments):
    """Entry point - sets up transport and runs bot."""
    
    logger.info("Creating transport...")
    
    # Transport configuration
    transport_params = {
        "webrtc": lambda: TransportParams(
            audio_in_enabled=True,
            audio_out_enabled=True,
            # VAD: Detects when you start/stop speaking
            vad_analyzer=SileroVADAnalyzer(params=VADParams(stop_secs=0.2)),
            # Turn Analyzer: Determines conversation turns
            turn_analyzer=LocalSmartTurnAnalyzerV3(),
        ),
    }
    
    # Create transport (WebRTC for local development)
    transport = await create_transport(runner_args, transport_params)
    
    # Run the bot
    await run_simple_bot(transport, runner_args)


if __name__ == "__main__":
    print("=" * 60)
    print("Example 5: Simple Voice Bot")
    print("=" * 60)
    print("\nThis combines all components:")
    print("  - STT (Deepgram): Your speech → text")
    print("  - LLM (OpenAI): Text → intelligent response")
    print("  - TTS (Cartesia): Response → speech")
    print("  - VAD: Detects when you're speaking")
    print("  - Context: Remembers conversation")
    print("\nTo run:")
    print("  uv run examples/example_05_simple_bot.py --transport webrtc")
    print("\nThen open the WebRTC URL in your browser!")
    print("=" * 60)
    
    from pipecat.runner.run import main
    main()

