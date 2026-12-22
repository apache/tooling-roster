// For the components' tests: an answer whose body arrives only when the test says it, so that a newer
// reading can answer first - a refusal is read in two steps, and the second may come last.

export function slowAnswer(status: number): { response: Response; say: (text: string) => void } {
  let body: ReadableStreamDefaultController<Uint8Array> | undefined;
  const response = new Response(new ReadableStream<Uint8Array>({ start: (controller) => void (body = controller) }), {
    status
  });
  const say = (text: string) => {
    body?.enqueue(new TextEncoder().encode(text));
    body?.close();
  };
  return { response, say };
}

/** Lets what was waiting on a body said just now run. */
export const settled = () => new Promise((done) => setTimeout(done, 0));
