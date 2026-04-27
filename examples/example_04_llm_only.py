"""
Example 4: LLM (Large Language Model) Basics

This example shows how to use OpenAI's LLM to generate responses.
You'll need: OPENAI_API_KEY in your .env file

Run: uv run examples/example_04_llm_only.py
"""

import os
import asyncio
from dotenv import load_dotenv
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.pipeline.pipeline import Pipeline
from pipecat.processors.frame_processor import FrameProcessor
from pipecat.frames.frames import TextFrame, Frame, LLMMessagesFrame, LLMResponseStartFrame, LLMResponseEndFrame, LLMFullResponseFrame
from pipecat.processors.aggregators.llm_response_universal import LLMResponseAggregator
from pipecat.processors.aggregators.llm_context import LLMContext


# Load environment variables
load_dotenv()


# Processor to print LLM interactions
class LLMLogger(FrameProcessor):
    """Logs LLM input and output."""
    
    async def process_frame(self, frame: Frame, direction: str):
        if isinstance(frame, LLMMessagesFrame):
            print("\n>>> SENDING TO LLM:")
            for msg in frame.messages:
                role = msg.get("role", "unknown")
                content = msg.get("content", "")
                print(f"    [{role.upper()}]: {content[:100]}{'...' if len(content) > 100 else ''}")
        
        elif isinstance(frame, LLMResponseStartFrame):
            print("\n>>> LLM STARTED RESPONDING...")
        
        elif isinstance(frame, LLMFullResponseFrame):
            print(f"\n>>> LLM RESPONSE: {frame.text}")
        
        elif isinstance(frame, LLMResponseEndFrame):
            print(">>> LLM FINISHED RESPONDING\n")
        
        await self.push_frame(frame, direction)


async def main():
    print("=" * 60)
    print("Example 4: LLM (Large Language Model) with OpenAI")
    print("=" * 60)
    
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        print("\nERROR: OPENAI_API_KEY not found in .env file")
        print("Please add: OPENAI_API_KEY=your_key_here")
        return
    
    print("\nInitializing OpenAI LLM service...")
    
    # Create LLM service
    llm = OpenAILLMService(api_key=api_key)
    
    # Create context to manage conversation history
    messages = [
        {
            "role": "system",
            "content": "You are a helpful assistant. Keep responses brief (1-2 sentences).",
        },
    ]
    context = LLMContext(messages)
    
    # Aggregator to collect LLM responses
    aggregator = LLMResponseAggregator(context=context)
    
    # Create pipeline
    pipeline = Pipeline([
        aggregator.user(),  # Collects user messages
        llm,                # Generates AI responses
        aggregator.assistant(),  # Collects assistant messages
        LLMLogger(),        # Logs everything
    ])
    
    print("\n" + "=" * 60)
    print("How LLM Works in Pipecat:")
    print("=" * 60)
    print("1. TextFrame (user message) comes in")
    print("2. Context aggregator adds it to conversation history")
    print("3. LLMMessagesFrame is created with full context")
    print("4. LLM processes and generates response")
    print("5. LLMResponseFrame contains the generated text")
    print("6. Response is added back to context")
    print()
    print("Context Management:")
    print("- Maintains conversation history")
    print("- LLM can refer to previous messages")
    print("- System prompt sets bot personality")
    print("=" * 60)
    
    # Simulate a conversation
    print("\n>>> Simulating conversation:")
    
    # User message 1
    print("\n--- Turn 1 ---")
    await pipeline.process_frame(
        TextFrame(text="What is the capital of France?"),
        "forward"
    )
    
    # Wait a moment for processing
    await asyncio.sleep(2)
    
    # User message 2 (LLM should remember context)
    print("\n--- Turn 2 ---")
    await pipeline.process_frame(
        TextFrame(text="What about Italy?"),
        "forward"
    )
    
    await asyncio.sleep(2)
    
    print("\n" + "=" * 60)
    print("Key Takeaway:")
    print("- LLM is the 'brain' that generates intelligent responses")
    print("- Context aggregator maintains conversation memory")
    print("- This is what makes the bot conversational!")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(main())

