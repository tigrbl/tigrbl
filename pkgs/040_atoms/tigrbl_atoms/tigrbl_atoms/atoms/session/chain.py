"""A continuation is a linked atom or None at the end of a session."""


async def run_session_chain(ctx, first):
    step = first
    while step is not None:
        step = await step(ctx)
