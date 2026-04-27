# Pipecat Learning Examples

Welcome! These examples will teach you Pipecat step-by-step.

## Prerequisites

1. Make sure you have API keys in your `.env` file:
   ```
   DEEPGRAM_API_KEY=your_key_here
   OPENAI_API_KEY=your_key_here
   CARTESIA_API_KEY=your_key_here
   ```

2. Install dependencies:
   ```bash
   uv sync
   ```

## Learning Path

Follow these examples in order:

### 1. `example_01_basic_pipeline.py` - Understanding Pipelines
**What you'll learn:**
- How data flows through processors
- The concept of a processing pipeline
- Frame-based architecture

**Run:**
```bash
uv run examples/example_01_basic_pipeline.py
```

**Key Concept:** Pipecat processes data as "frames" that flow through a pipeline of processors.

---

### 2. `example_02_stt_only.py` - Speech-to-Text
**What you'll learn:**
- How STT services work
- Converting audio to text
- Setting up Deepgram

**Run:**
```bash
uv run examples/example_02_stt_only.py
```

**Key Concept:** STT is the first step - it converts your spoken words into text that the AI can understand.

---

### 3. `example_03_tts_only.py` - Text-to-Speech
**What you'll learn:**
- How TTS services work
- Converting text to audio
- Setting up Cartesia

**Run:**
```bash
uv run examples/example_03_tts_only.py
```

**Key Concept:** TTS is the last step - it converts AI text responses into speech you can hear.

---

### 4. `example_04_llm_only.py` - Large Language Model
**What you'll learn:**
- How LLMs integrate with Pipecat
- Context management
- Conversation history
- Generating intelligent responses

**Run:**
```bash
uv run examples/example_04_llm_only.py
```

**Key Concept:** The LLM is the "brain" - it generates intelligent responses based on context.

---

### 5. `example_05_simple_bot.py` - Complete Voice Bot
**What you'll learn:**
- Putting all pieces together
- Real-time voice interaction
- WebRTC transport
- Complete pipeline setup

**Run:**
```bash
uv run examples/example_05_simple_bot.py --transport webrtc
```

**Key Concept:** A complete bot chains STT → LLM → TTS in a pipeline with context management.

---

## Key Concepts Summary

### Pipeline Architecture
```
Input → Processor 1 → Processor 2 → ... → Processor N → Output
```

### Voice Bot Flow
```
Your Voice
    ↓
[VAD] Detects speech
    ↓
[STT] Speech → Text
    ↓
[Context] Add to history
    ↓
[LLM] Generate response
    ↓
[Context] Save response
    ↓
[TTS] Text → Speech
    ↓
Bot's Voice
```

### Components

| Component | Purpose | Service Example |
|-----------|---------|----------------|
| **STT** | Speech to Text | Deepgram |
| **LLM** | Generate responses | OpenAI GPT |
| **TTS** | Text to Speech | Cartesia |
| **VAD** | Detect voice activity | Silero |
| **Transport** | Connection method | WebRTC, Daily |
| **Context** | Conversation memory | LLMContext |

## Next Steps

After understanding these examples:

1. **Modify `example_05_simple_bot.py`:**
   - Change the system prompt
   - Try different TTS voices
   - Adjust VAD sensitivity

2. **Explore the main `bot.py`:**
   - See how Daily transport works
   - Understand event handlers
   - Learn about metrics

3. **Build your own:**
   - Create custom processors
   - Add new services
   - Integrate with other APIs

## Common Questions

**Q: Why do I need VAD?**
A: VAD (Voice Activity Detection) tells the bot when you're speaking vs. when it should respond. Without it, the bot might interrupt you or miss when you stop talking.

**Q: What's the difference between VAD and Turn Analyzer?**
A: VAD detects speech/noise. Turn Analyzer determines natural conversation turns (when it's appropriate to respond).

**Q: Can I use other services?**
A: Yes! Pipecat supports multiple providers for STT, TTS, and LLM. Check the Pipecat docs for alternatives.

**Q: How does context work?**
A: Context maintains the conversation history. The LLM sees all previous messages, allowing for natural, contextual responses.

## Resources

- [Pipecat Documentation](https://pipecat.ai/docs)
- [Main bot.py](../bot.py) - Production example
- [Bot Explanation](../BOT_EXPLANATION.md) - Detailed explanation

