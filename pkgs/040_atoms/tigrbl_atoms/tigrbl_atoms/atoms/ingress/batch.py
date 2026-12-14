"""Sequential item dispatch shared by whole-message and request adapters."""


async def collect_replies(items, dispatch):
    replies = []
    for index, item in enumerate(items):
        response = await dispatch(index, item)
        if response is not None:
            replies.append(response)
    return replies
