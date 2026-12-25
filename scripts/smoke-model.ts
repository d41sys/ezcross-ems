// Stands in for a language model in scripts/smoke.sh, so that the agent flow needs no account and costs nothing.
// The agent server, its tools, the approval step and the backend behind it are the real ones.
//
//   "Run forecast task 3"  → calls the run_forecast tool for task 3, then answers with what the tool returned
//   anything else          → lists the forecast tasks, then answers with what the tool returned

type Message = { role: string; content: unknown }

function chunk(delta: object, finish_reason: string | null = null): string {
  return `data: ${JSON.stringify({ choices: [{ index: 0, delta, finish_reason }] })}\n\n`
}

function answer(messages: Message[]): string {
  const last = messages.at(-1)
  if (last?.role === 'tool') {
    return `${chunk({ content: `Tool result: ${String(last.content).slice(0, 600)}` })}${chunk({}, 'stop')}data: [DONE]\n\n`
  }
  const text = JSON.stringify(last?.content ?? '')
  const task = /run forecast task (\d+)/i.exec(text)
  const call = task
    ? { name: 'run_forecast', arguments: JSON.stringify({ task_id: Number(task[1]) }) }
    : { name: 'list_forecast_tasks', arguments: '{}' }
  const id = `call_${messages.length}`
  return `${chunk({ tool_calls: [{ index: 0, id, type: 'function', function: call }] })}${chunk({}, 'tool_calls')}data: [DONE]\n\n`
}

Bun.serve({
  hostname: '127.0.0.1',
  port: Number(process.env.SMOKE_MODEL_PORT),
  async fetch(request) {
    if (new URL(request.url).pathname === '/v1/models') return Response.json({ data: [{ id: 'smoke' }] })
    const { messages } = (await request.json()) as { messages: Message[] }
    return new Response(answer(messages), { headers: { 'content-type': 'text/event-stream' } })
  },
})
