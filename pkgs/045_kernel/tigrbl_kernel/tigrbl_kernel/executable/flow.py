"""Infer block input stack depths with a worklist, including exceptional edges."""


def block_depths(body):
    if not body.blocks:
        return {}
    blocks = {block.instructions[0].offset: block for block in body.blocks}
    pending = [(next(iter(blocks)), 0)]
    depths = {}
    while pending:
        offset, depth = pending.pop()
        if offset in depths:
            if depths[offset] != depth:
                raise ValueError(f"inconsistent stack at {offset}: {depths[offset]} vs {depth}")
            continue
        if offset not in blocks:
            raise ValueError(f"unknown block at {offset}")
        block = blocks[offset]
        depths[offset] = depth
        for region in body.handlers:
            if region.start <= offset < region.end:
                pending.append((region.target, region.stack_depth + 1 + region.push_last_instruction))
        for op in block.instructions:
            if not 0 <= depth <= body.source.co_stacksize:
                raise ValueError(f"invalid input depth {depth} at {op.offset}")
            if op.target is not None:
                pending.append((op.target, depth + op.taken_stack_delta))
            depth += op.stack_delta
            if not 0 <= depth <= body.source.co_stacksize:
                raise ValueError(f"invalid output depth {depth} at {op.offset}")
        pending.extend((target, depth) for target in block.successors if target != op.target)
    return depths
