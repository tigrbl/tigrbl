#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <stddef.h>
#include <stdio.h>
#include <sys/stat.h>

typedef struct {
    PyObject_VAR_HEAD
    PyObject *module;
    PyObject *handled, *namespace;
    Py_ssize_t sp, locals, capacity;
    unsigned pc, await_done, fault;
    int generator, delegating, busy;
    int suspended, running, done, returning;
    PyObject *(*resume)(PyObject *, PyObject *);
    PyObject *values[1];
} Frame;

static int visit_frame(Frame *f, visitproc visit, void *arg) {
    Py_VISIT(f->module);
    Py_VISIT(f->handled);
    Py_VISIT(f->namespace);
    for (Py_ssize_t i = 0; i < f->locals + f->sp; ++i) Py_VISIT(f->values[i]);
    return 0;
}

static int clear_frame(Frame *f) {
    f->done = 1;
    for (Py_ssize_t i = 0; i < f->locals + f->sp; ++i) Py_CLEAR(f->values[i]);
    f->sp = 0;
    Py_CLEAR(f->module);
    Py_CLEAR(f->handled);
    Py_CLEAR(f->namespace);
    return 0;
}

static void free_frame(Frame *f) {
    if (f->generator && PyObject_CallFinalizerFromDealloc((PyObject *)f) < 0) return;
    PyObject_GC_UnTrack(f);
    clear_frame(f);
    PyObject_GC_Del(f);
}

static PyObject *resume_frame(Frame *f, PyObject *value) {
    if (f->running) {
        PyErr_SetString(PyExc_ValueError, "coroutine already executing");
        return NULL;
    }
    if (f->done) {
        if (f->generator) { PyErr_SetNone(PyExc_StopIteration); return NULL; }
        PyErr_SetString(PyExc_RuntimeError, "cannot reuse already awaited coroutine");
        return NULL;
    }
    if (!f->suspended && value != Py_None) {
        PyErr_SetString(PyExc_TypeError, "cannot send non-None value to a just-started coroutine");
        return NULL;
    }
    f->running = 1;
    PyObject *previous = PyErr_GetHandledException();
    PyErr_SetHandledException(f->handled);
    PyObject *result = f->resume((PyObject *)f, value);
    Py_XSETREF(f->handled, PyErr_GetHandledException());
    PyErr_SetHandledException(previous);
    Py_XDECREF(previous);
    f->running = 0;
    if (!result) {
        if (!f->returning && (PyErr_ExceptionMatches(PyExc_StopIteration)
                || (f->generator == 2 && PyErr_ExceptionMatches(PyExc_StopAsyncIteration)))) {
            PyObject *cause = PyErr_GetRaisedException();
            PyObject *error = PyObject_CallFunction(PyExc_RuntimeError, "s", f->generator ? "generator raised StopIteration" : "coroutine raised StopIteration");
            if (error) {
                PyException_SetCause(error, cause);
                PyErr_SetRaisedException(error);
            } else {
                Py_DECREF(cause);
            }
        }
        clear_frame(f);
    }
    return result;
}

static PyObject *send_frame(Frame *f, PyObject *value) { return resume_frame(f, value); }

static PyObject *throw_frame(Frame *f, PyObject *exception) {
    if (f->running) {
        PyErr_SetString(PyExc_ValueError, "coroutine already executing");
        return NULL;
    }
    if (f->delegating && f->suspended && !f->done) {
        PyObject *delegate = f->values[f->locals + f->sp - 1], *method;
        int has_method = PyObject_GetOptionalAttrString(delegate, "throw", &method);
        if (has_method < 0) goto failed;
        if (has_method) {
            f->running = 1;
            PyObject *result = PyObject_CallOneArg(method, exception);
            Py_DECREF(method);
            f->running = 0;
            if (result) return result;
            if (!PyErr_ExceptionMatches(PyExc_StopIteration)) goto failed;
            PyObject *stop = PyErr_GetRaisedException();
            PyObject *value = PyObject_GetAttrString(stop, "value");
            Py_DECREF(stop);
            if (!value) goto failed;
            f->pc = f->await_done;
            result = send_frame(f, value);
            Py_DECREF(value);
            return result;
        }
    }
    if (PyExceptionInstance_Check(exception)) {
        PyErr_SetRaisedException(Py_NewRef(exception));
    } else if (PyExceptionClass_Check(exception)) {
        PyErr_SetNone(exception);
    } else {
        PyErr_SetString(PyExc_TypeError, "exceptions must derive from BaseException");
    }
failed:
    if (f->suspended && !f->done) return resume_frame(f, NULL);
    clear_frame(f);
    return NULL;
}

static PyObject *close_frame(Frame *f, PyObject *ignored) {
    if (f->running) {
        PyErr_SetString(PyExc_ValueError, "coroutine already executing");
        return NULL;
    }
    PyObject *result = NULL;
    if (f->delegating && f->suspended && !f->done) {
        PyObject *delegate = f->values[f->locals + f->sp - 1], *method;
        int has_method = PyObject_GetOptionalAttrString(delegate, "close", &method);
        if (has_method < 0) {
            clear_frame(f);
            return NULL;
        }
        if (has_method) {
            f->running = 1;
            result = PyObject_CallNoArgs(method);
            Py_DECREF(method);
            f->running = 0;
            if (!result) {
                clear_frame(f);
                return NULL;
            }
            Py_DECREF(result);
        }
    }
    if (f->suspended && !f->done) {
        PyErr_SetNone(PyExc_GeneratorExit);
        result = resume_frame(f, NULL);
        if (result) {
            Py_DECREF(result);
            PyErr_SetString(PyExc_RuntimeError, "coroutine ignored GeneratorExit");
            return NULL;
        }
        if (!PyErr_ExceptionMatches(PyExc_GeneratorExit) && !PyErr_ExceptionMatches(PyExc_StopIteration))
            return NULL;
        PyErr_Clear();
    }
    clear_frame(f);
    Py_RETURN_NONE;
}

static PyObject *next_frame(PyObject *f) { return send_frame((Frame *)f, Py_None); }

static PyObject *await_frame(PyObject *f) { return Py_NewRef(f); }

static PyAsyncMethods frame_async = {.am_await = await_frame};
static PyMethodDef frame_methods[] = {
    {"send", (PyCFunction)send_frame, METH_O, NULL},
    {"throw", (PyCFunction)throw_frame, METH_O, NULL},
    {"close", (PyCFunction)close_frame, METH_NOARGS, NULL},
    {NULL}
};
static PyTypeObject frame_type = {
    PyVarObject_HEAD_INIT(NULL, 0)
    .tp_name = "_tgpkhot_program.NativeCoroutine",
    .tp_basicsize = offsetof(Frame, values),
    .tp_itemsize = sizeof(PyObject *),
    .tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HAVE_GC,
    .tp_traverse = (traverseproc)visit_frame,
    .tp_clear = (inquiry)clear_frame,
    .tp_dealloc = (destructor)free_frame,
    .tp_as_async = &frame_async,
    .tp_iter = PyObject_SelfIter,
    .tp_iternext = next_frame,
    .tp_methods = frame_methods,
};

static void finalize_generator(PyObject *object) {
    Frame *f = (Frame *)object;
    if (f->done || !f->suspended) return;
    PyObject *error = PyErr_GetRaisedException();
    PyObject *result = close_frame(f, NULL);
    if (!result) PyErr_WriteUnraisable(object);
    Py_XDECREF(result);
    PyErr_SetRaisedException(error);
}

static PyTypeObject generator_type = {
    PyVarObject_HEAD_INIT(NULL, 0)
    .tp_name = "_tgpkhot_program.NativeGenerator",
    .tp_finalize = finalize_generator,
    .tp_basicsize = offsetof(Frame, values),
    .tp_itemsize = sizeof(PyObject *),
    .tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HAVE_GC,
    .tp_traverse = (traverseproc)visit_frame,
    .tp_clear = (inquiry)clear_frame,
    .tp_dealloc = (destructor)free_frame,
    .tp_iter = PyObject_SelfIter,
    .tp_iternext = next_frame,
    .tp_methods = frame_methods,
};

typedef struct {
    Py_ssize_t positional, positional_only, named;
    int varargs, varkw;
    Py_ssize_t defaults, kwdefaults, qualname;
    const Py_ssize_t *names;
} Signature;

static int bind_arguments(Frame *f, const Signature *sig, PyObject *pool, PyObject *env,
                          PyObject *const *args, Py_ssize_t count, PyObject *keys) {
    PyObject *name = PyTuple_GET_ITEM(pool, sig->qualname);
    PyObject *defaults = env ? PyTuple_GET_ITEM(env, 1) : PyTuple_GET_ITEM(pool, sig->defaults);
    PyObject *kwdefaults = env ? PyTuple_GET_ITEM(env, 2) : PyTuple_GET_ITEM(pool, sig->kwdefaults);
    Py_ssize_t pos = sig->positional, named = sig->named;
    Py_ssize_t supplied = count < pos ? count : pos;
    Py_ssize_t required = pos - (defaults == Py_None ? 0 : PyTuple_GET_SIZE(defaults));
    for (Py_ssize_t i = 0; i < supplied; i++) f->values[i] = Py_NewRef(args[i]);
    if (sig->varargs) {
        PyObject *rest = f->values[named] = PyTuple_New(count - supplied);
        if (!rest) return -1;
        for (Py_ssize_t i = supplied; i < count; i++)
            PyTuple_SET_ITEM(rest, i - supplied, Py_NewRef(args[i]));
    }
    PyObject *extras = NULL;
    if (sig->varkw) {
        extras = f->values[named + sig->varargs] = PyDict_New();
        if (!extras) return -1;
    }
    for (Py_ssize_t j = 0; keys && j < PyTuple_GET_SIZE(keys); j++) {
        PyObject *key = PyTuple_GET_ITEM(keys, j);
        PyObject *value = args[count + j];
        if (!PyUnicode_Check(key)) {
            PyErr_SetString(PyExc_TypeError, "keywords must be strings");
            return -1;
        }
        Py_ssize_t i = sig->positional_only;
        for (; i < named; i++) {
            int equal = PyObject_RichCompareBool(PyTuple_GET_ITEM(pool, sig->names[i]), key, Py_EQ);
            if (equal < 0) return -1;
            if (equal) break;
        }
        if (i < named) {
            if (f->values[i]) {
                PyErr_Format(PyExc_TypeError, "%U() got multiple values for argument '%U'", name, key);
                return -1;
            }
            f->values[i] = Py_NewRef(value);
        } else if (extras) {
            if (PyDict_SetItem(extras, key, value) < 0) return -1;
        } else {
            PyErr_Format(PyExc_TypeError, "%U() got an unexpected keyword argument '%U'", name, key);
            return -1;
        }
    }
    if (count > pos && !sig->varargs) {
        PyErr_Format(PyExc_TypeError, "%U() takes %zd positional arguments but %zd were given", name, pos, count);
        return -1;
    }
    for (Py_ssize_t i = supplied; i < named; i++) {
        if (f->values[i]) continue;
        PyObject *key = PyTuple_GET_ITEM(pool, sig->names[i]);
        PyObject *value = NULL;
        if (i < pos && i >= required) value = PyTuple_GET_ITEM(defaults, i - required);
        if (i >= pos && kwdefaults != Py_None) value = PyDict_GetItemWithError(kwdefaults, key);
        if (!value) {
            if (!PyErr_Occurred())
                PyErr_Format(PyExc_TypeError, "%U() missing 1 required %s argument: '%U'",
                             name, i < pos ? "positional" : "keyword-only", key);
            return -1;
        }
        f->values[i] = Py_NewRef(value);
    }
    return 0;
}

/* Each async generator operation has an independent, one-shot awaitable.
   A suspended delegate yields to the event loop. A user yield completes
   the operation without completing the underlying generator. */
typedef struct {
    PyObject_HEAD
    Frame *frame;
    PyObject *initial;
    int mode, active, finished;
} AsyncStep;

static PyObject *finish_coroutine(PyObject *value);

static void end_step(AsyncStep *step) {
    if (step->active) step->frame->busy = 0;
    step->active = 0;
    step->finished = 1;
}

static int visit_step(AsyncStep *step, visitproc visit, void *arg) {
    Py_VISIT(step->frame);
    Py_VISIT(step->initial);
    return 0;
}

static int clear_step(AsyncStep *step) {
    end_step(step);
    Py_CLEAR(step->frame);
    Py_CLEAR(step->initial);
    return 0;
}

static void free_step(AsyncStep *step) {
    PyObject_GC_UnTrack(step);
    clear_step(step);
    PyObject_GC_Del(step);
}

static PyObject *advance_step(AsyncStep *step, PyObject *value, int throwing) {
    Frame *f = step->frame;
    if (step->finished || (!step->active && f->busy)) {
        PyErr_SetString(PyExc_RuntimeError, step->finished ?
            "cannot reuse async generator operation" : "asynchronous generator is already running");
        return NULL;
    }
    if (!step->active) {
        if (!throwing && value != Py_None) {
            PyErr_SetString(PyExc_TypeError, "cannot send non-None to a new awaitable");
            return NULL;
        }
        if (f->done) {
            end_step(step);
            PyErr_SetNone(step->mode ? PyExc_StopIteration : PyExc_StopAsyncIteration);
            return NULL;
        }
        step->active = f->busy = 1;
        if (!throwing) {
            value = step->initial;
            throwing = step->mode != 0;
        }
    }
    PyObject *result = throwing ? throw_frame(f, value) : resume_frame(f, value);
    if (result && f->delegating) return result;
    end_step(step);
    if (result) {
        if (step->mode != 2) return finish_coroutine(result);
        Py_DECREF(result);
        PyErr_SetString(PyExc_RuntimeError, "async generator ignored GeneratorExit");
    } else if (step->mode == 2 && (PyErr_ExceptionMatches(PyExc_GeneratorExit) ||
                                    PyErr_ExceptionMatches(PyExc_StopIteration))) {
        PyErr_SetNone(PyExc_StopIteration);
    } else if (f->returning && PyErr_ExceptionMatches(PyExc_StopIteration)) {
        PyErr_SetNone(PyExc_StopAsyncIteration);
    }
    return NULL;
}

static PyObject *step_send(AsyncStep *step, PyObject *value) { return advance_step(step, value, 0); }
static PyObject *step_throw(AsyncStep *step, PyObject *error) { return advance_step(step, error, 1); }
static PyObject *step_next(PyObject *step) { return step_send((AsyncStep *)step, Py_None); }
static PyObject *step_close(AsyncStep *step, PyObject *unused) { end_step(step); Py_RETURN_NONE; }

static PyMethodDef step_methods[] = {
    {"send", (PyCFunction)step_send, METH_O, NULL},
    {"throw", (PyCFunction)step_throw, METH_O, NULL},
    {"close", (PyCFunction)step_close, METH_NOARGS, NULL},
    {NULL}
};
static PyTypeObject step_type = {
    PyVarObject_HEAD_INIT(NULL, 0)
    .tp_name = "_tgpkhot_program.AsyncStep",
    .tp_basicsize = sizeof(AsyncStep),
    .tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HAVE_GC,
    .tp_traverse = (traverseproc)visit_step,
    .tp_clear = (inquiry)clear_step,
    .tp_dealloc = (destructor)free_step,
    .tp_as_async = &frame_async,
    .tp_iter = PyObject_SelfIter,
    .tp_iternext = step_next,
    .tp_methods = step_methods,
};

static PyObject *new_step(PyObject *frame, PyObject *value, int mode) {
    AsyncStep *step = PyObject_GC_New(AsyncStep, &step_type);
    if (!step) return NULL;
    step->frame = (Frame *)Py_NewRef(frame);
    step->initial = Py_NewRef(value);
    step->mode = mode;
    step->active = step->finished = 0;
    PyObject_GC_Track(step);
    return (PyObject *)step;
}

static PyObject *agen_next(PyObject *f) { return new_step(f, Py_None, 0); }
static PyObject *agen_send(PyObject *f, PyObject *value) { return new_step(f, value, 0); }
static PyObject *agen_throw(PyObject *f, PyObject *exc) { return new_step(f, exc, 1); }
static PyObject *agen_close(PyObject *f, PyObject *unused) { return new_step(f, PyExc_GeneratorExit, 2); }

static PyAsyncMethods agen_async = {.am_aiter = PyObject_SelfIter, .am_anext = agen_next};
static PyMethodDef agen_methods[] = {
    {"asend", agen_send, METH_O, NULL},
    {"athrow", agen_throw, METH_O, NULL},
    {"aclose", agen_close, METH_NOARGS, NULL},
    {NULL}
};
static PyTypeObject agen_type = {
    PyVarObject_HEAD_INIT(NULL, 0)
    .tp_name = "_tgpkhot_program.NativeAsyncGenerator",
    .tp_basicsize = offsetof(Frame, values),
    .tp_itemsize = sizeof(PyObject *),
    .tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HAVE_GC,
    .tp_traverse = (traverseproc)visit_frame,
    .tp_clear = (inquiry)clear_frame,
    .tp_dealloc = (destructor)free_frame,
    .tp_as_async = &agen_async,
    .tp_methods = agen_methods,
};

static Frame *make_frame(PyObject *module, PyObject *pool, PyObject *env, int generator, const Signature *sig,
                         PyObject *const *args, Py_ssize_t count, PyObject *keys,
                         Py_ssize_t locals, Py_ssize_t capacity,
                         PyObject *(*resume)(PyObject *, PyObject *)) {
    Frame *f = (Frame *)PyType_GenericAlloc(generator == 2 ? &agen_type : generator ? &generator_type : &frame_type, locals + capacity);
    if (!f) return NULL;
    f->module = Py_NewRef(module);
    f->generator = generator;
    f->locals = locals;
    f->capacity = capacity;
    f->resume = resume;
    if (bind_arguments(f, sig, pool, env, args, count, keys) < 0) {
        Py_DECREF(f);
        return NULL;
    }
    return f;
}

static int push(Frame *f, PyObject *value) {
    if (!value) return -1;
    f->values[f->locals + f->sp++] = value;
    return 0;
}

static PyObject *pop(Frame *f) {
    return f->values[f->locals + --f->sp];
}

static PyObject *peek(Frame *f, Py_ssize_t depth) {
    return f->values[f->locals + f->sp - depth];
}

static void drop(Frame *f, Py_ssize_t count) {
    while (count-- > 0) Py_XDECREF(pop(f));
}

/* A nested function owns its callable, metadata and descriptor behavior.
   There is no Python code object to execute at runtime. */
typedef struct {
    PyObject_HEAD
    PyObject *callable, *attributes, *weakrefs;
} LinkedFunction;

static int visit_function(LinkedFunction *fn, visitproc visit, void *arg) {
    Py_VISIT(fn->callable);
    Py_VISIT(fn->attributes);
    return 0;
}

static int clear_function(LinkedFunction *fn) {
    Py_CLEAR(fn->callable);
    Py_CLEAR(fn->attributes);
    return 0;
}

static void free_function(LinkedFunction *fn) {
    PyObject_GC_UnTrack(fn);
    if (fn->weakrefs) PyObject_ClearWeakRefs((PyObject *)fn);
    clear_function(fn);
    PyObject_GC_Del(fn);
}

static PyObject *invoke_function(PyObject *self, PyObject *args, PyObject *kwargs) {
    return PyObject_Call(((LinkedFunction *)self)->callable, args, kwargs);
}

static PyObject *bind_method(PyObject *self, PyObject *instance, PyObject *owner) {
    return instance ? PyMethod_New(self, instance) : Py_NewRef(self);
}

static PyGetSetDef function_properties[] = {
    {"__dict__", PyObject_GenericGetDict, PyObject_GenericSetDict, NULL, NULL},
    {NULL}
};

static PyTypeObject linked_function_type = {
    PyVarObject_HEAD_INIT(NULL, 0)
    .tp_name = "_tgpkhot_program.LinkedFunction",
    .tp_basicsize = sizeof(LinkedFunction),
    .tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HAVE_GC,
    .tp_traverse = (traverseproc)visit_function,
    .tp_clear = (inquiry)clear_function,
    .tp_dealloc = (destructor)free_function,
    .tp_call = invoke_function,
    .tp_descr_get = bind_method,
    .tp_getset = function_properties,
    .tp_dictoffset = offsetof(LinkedFunction, attributes),
    .tp_weaklistoffset = offsetof(LinkedFunction, weakrefs),
};

static PyObject *bind_nested(Frame *f, PyMethodDef *body, unsigned layout,
                             PyObject *name, PyObject *qualname, PyObject *module_name, PyObject *doc) {
    PyObject *defaults = Py_None, *kw = Py_None, *cells = Py_None, *annotations = NULL;
    int depth = 0;
    for (; layout; layout >>= 4) {
        PyObject *value = peek(f, ++depth);
        switch (layout & 15) {
            case 1: defaults = value; break;
            case 2: kw = value; break;
            case 4: annotations = value; break;
            case 8: cells = value; break;
        }
    }
    PyObject *types = PyDict_New();
    if (!types) return NULL;
    if (annotations) {
        if (!PyTuple_Check(annotations) || PyTuple_GET_SIZE(annotations) % 2) {
            PyErr_SetString(PyExc_TypeError, "invalid function annotations");
            Py_DECREF(types);
            return NULL;
        }
        for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(annotations); i += 2) {
            if (PyDict_SetItem(types, PyTuple_GET_ITEM(annotations, i),
                               PyTuple_GET_ITEM(annotations, i + 1)) < 0) {
                Py_DECREF(types);
                return NULL;
            }
        }
    }
    PyObject *attrs = Py_BuildValue("{s:O,s:O,s:O,s:O,s:O,s:O,s:O,s:O}",
        "__name__", name, "__qualname__", qualname, "__module__", module_name,
        "__doc__", doc, "__annotations__", types, "__defaults__", defaults,
        "__kwdefaults__", kw, "__closure__", cells);
    Py_DECREF(types);
    if (!attrs) return NULL;
    PyObject *env = PyTuple_Pack(4, f->module, defaults, kw, cells);
    drop(f, depth);
    PyObject *callable = env ? PyCFunction_NewEx(body, env, NULL) : NULL;
    Py_XDECREF(env);
    LinkedFunction *fn = callable ? PyObject_GC_New(LinkedFunction, &linked_function_type) : NULL;
    if (!fn) {
        Py_XDECREF(callable);
        Py_DECREF(attrs);
        return NULL;
    }
    fn->callable = callable;
    fn->attributes = attrs;
    fn->weakrefs = NULL;
    PyObject_GC_Track(fn);
    return (PyObject *)fn;
}

static int install_cells(Frame *f, PyObject *cells, Py_ssize_t count) {
    if (!PyTuple_Check(cells) || PyTuple_GET_SIZE(cells) != count) {
        PyErr_SetString(PyExc_SystemError, "invalid linked closure");
        return -1;
    }
    for (Py_ssize_t i = 0; i < count; i++) {
        PyObject *cell = PyTuple_GET_ITEM(cells, i);
        if (!PyCell_Check(cell)) {
            PyErr_SetString(PyExc_SystemError, "invalid linked cell");
            return -1;
        }
        f->values[f->locals - count + i] = Py_NewRef(cell);
    }
    return 0;
}

static int unwind(Frame *f, Py_ssize_t depth, int lasti, unsigned offset) {
    PyObject *exception = PyErr_GetRaisedException();
    if (!exception) {
        PyErr_SetString(PyExc_SystemError, "native exception edge without an active error");
        return -1;
    }
    if (f->sp < depth) {
        Py_DECREF(exception);
        PyErr_SetString(PyExc_SystemError, "invalid native exception stack depth");
        return -1;
    }
    drop(f, f->sp - depth);
    if (lasti && push(f, PyLong_FromUnsignedLong(offset)) < 0) {
        Py_DECREF(exception);
        return -1;
    }
    return push(f, exception);
}

static void push_exc_info(Frame *f) {
    PyObject *exception = pop(f);
    PyObject *previous = PyErr_GetHandledException();
    push(f, previous ? previous : Py_NewRef(Py_None));
    push(f, exception);
    PyErr_SetHandledException(exception);
}

static void pop_except(Frame *f) {
    PyObject *previous = pop(f);
    PyErr_SetHandledException(previous == Py_None ? NULL : previous);
    Py_DECREF(previous);
}

static PyObject *check_exc_match(PyObject *exception, PyObject *type) {
    if (PyTuple_Check(type)) {
        for (Py_ssize_t index = 0; index < PyTuple_GET_SIZE(type); ++index) {
            if (!PyExceptionClass_Check(PyTuple_GET_ITEM(type, index))) goto invalid;
        }
    } else if (!PyExceptionClass_Check(type)) {
        goto invalid;
    }
    return PyBool_FromLong(PyErr_GivenExceptionMatches(exception, type));
invalid:
    PyErr_SetString(PyExc_TypeError, "catching classes that do not inherit from BaseException is not allowed");
    return NULL;
}

static PyObject *normalize_exception(PyObject *value) {
    if (PyExceptionInstance_Check(value)) return Py_NewRef(value);
    if (PyExceptionClass_Check(value)) {
        PyObject *exception = PyObject_CallNoArgs(value);
        if (!exception || PyExceptionInstance_Check(exception)) return exception;
        Py_DECREF(exception);
    }
    PyErr_SetString(PyExc_TypeError, "exceptions must derive from BaseException");
    return NULL;
}

static void raise_native(Frame *f, int argc) {
    PyObject *cause_value = argc == 2 ? pop(f) : NULL;
    PyObject *value = argc ? pop(f) : NULL;
    PyObject *exception = value ? normalize_exception(value) : PyErr_GetHandledException();
    Py_XDECREF(value);
    if (!exception) {
        Py_XDECREF(cause_value);
        if (!PyErr_Occurred()) PyErr_SetString(PyExc_RuntimeError, "No active exception to reraise");
        return;
    }
    if (cause_value) {
        PyObject *cause = cause_value == Py_None ? NULL : normalize_exception(cause_value);
        Py_DECREF(cause_value);
        if (PyErr_Occurred()) {
            Py_DECREF(exception);
            return;
        }
        PyException_SetCause(exception, cause);
    }
    PyErr_SetObject((PyObject *)Py_TYPE(exception), exception);
    Py_DECREF(exception);
}

static PyObject *call(Frame *f, Py_ssize_t nargs, int keywords) {
    PyObject *names = keywords ? pop(f) : NULL;
    Py_ssize_t positional = names ? nargs - PyTuple_GET_SIZE(names) : nargs;
    PyObject *receiver = peek(f, nargs + 1);
    PyObject *callable = peek(f, nargs + 2);
    PyObject **args = f->values + f->locals + f->sp - nargs;
    PyObject *result = receiver
        ? PyObject_Vectorcall(callable, args - 1, (size_t)positional + 1, names)
        : PyObject_Vectorcall(callable, args, (size_t)positional, names);
    drop(f, nargs + 2);
    Py_XDECREF(names);
    return result;
}

static PyObject *binary(Frame *f, PyObject *(*op)(PyObject *, PyObject *)) {
    PyObject *right = pop(f), *left = pop(f);
    PyObject *result = op(left, right);
    Py_DECREF(right);
    Py_DECREF(left);
    return result;
}

static PyObject *compare(Frame *f, int op) {
    PyObject *right = pop(f), *left = pop(f);
    PyObject *result = PyObject_RichCompare(left, right, op);
    Py_DECREF(right);
    Py_DECREF(left);
    return result;
}

static int truth(Frame *f, int retain) {
    PyObject *value = pop(f);
    int result = PyObject_IsTrue(value);
    Py_DECREF(value);
    if (retain && result >= 0) push(f, PyBool_FromLong(result));
    return result;
}

static PyObject *mapping(Frame *f, Py_ssize_t size, int constant_keys) {
    PyObject *keys = constant_keys ? pop(f) : NULL;
    PyObject *result = PyDict_New();
    Py_ssize_t width = size * (constant_keys ? 1 : 2);
    if (result) {
        for (Py_ssize_t i = 0; i < size; ++i) {
            PyObject *key = constant_keys ? PyTuple_GET_ITEM(keys, i) : peek(f, width - 2*i);
            PyObject *value = peek(f, width - (constant_keys ? i : 2*i + 1));
            if (PyDict_SetItem(result, key, value) < 0) {
                Py_CLEAR(result);
                break;
            }
        }
    }
    Py_XDECREF(keys);
    drop(f, width);
    return result;
}

static PyObject *sequence(Frame *f, Py_ssize_t size, int list) {
    PyObject *result = list ? PyList_New(size) : PyTuple_New(size);
    if (result) {
        for (Py_ssize_t i = 0; i < size; ++i) {
            PyObject *value = Py_NewRef(peek(f, size - i));
            if (list) PyList_SET_ITEM(result, i, value);
            else PyTuple_SET_ITEM(result, i, value);
        }
    }
    drop(f, size);
    return result;
}

static int unpack(Frame *f, Py_ssize_t size) {
    PyObject *value = pop(f);
    PyObject *iterator = PyObject_GetIter(value);
    Py_DECREF(value);
    if (!iterator) return -1;
    PyObject *items = PyTuple_New(size);
    if (!items) goto failed;
    for (Py_ssize_t i = 0; i < size; ++i) {
        value = PyIter_Next(iterator);
        if (!value) {
            if (!PyErr_Occurred())
                PyErr_Format(PyExc_ValueError, "not enough values to unpack (expected %zd, got %zd)", size, i);
            goto failed;
        }
        PyTuple_SET_ITEM(items, i, value);
    }
    value = PyIter_Next(iterator);
    if (value) {
        Py_DECREF(value);
        PyErr_Format(PyExc_ValueError, "too many values to unpack (expected %zd)", size);
        goto failed;
    }
    if (PyErr_Occurred()) goto failed;
    for (Py_ssize_t i = size; i > 0; --i) push(f, Py_NewRef(PyTuple_GET_ITEM(items, i - 1)));
    Py_DECREF(items);
    Py_DECREF(iterator);
    return 0;
failed:
    Py_XDECREF(items);
    Py_DECREF(iterator);
    return -1;
}

static PyObject *awaitable(PyObject *value) {
    PyAsyncMethods *methods = Py_TYPE(value)->tp_as_async;
    PyObject *iterator = NULL;
    if (!methods || !methods->am_await) {
        PyErr_Format(PyExc_TypeError, "object %.200s can't be used in 'await' expression", Py_TYPE(value)->tp_name);
    } else {
        iterator = methods->am_await(value);
        if (iterator && !PyIter_Check(iterator)) {
            Py_CLEAR(iterator);
            PyErr_SetString(PyExc_TypeError, "__await__ returned a non-iterator");
        }
    }
    Py_DECREF(value);
    return iterator;
}

static PyObject *finish_coroutine(PyObject *value) {
    PyObject *exception = PyObject_CallOneArg(PyExc_StopIteration, value);
    Py_DECREF(value);
    if (exception) PyErr_SetRaisedException(exception);
    return NULL;
}

static PyObject *native_builtin(const char *name) {
    PyObject *value = PyDict_GetItemString(PyEval_GetBuiltins(), name);
    if (!value) PyErr_Format(PyExc_NameError, "name '%s' is not defined", name);
    return Py_XNewRef(value);
}

static PyObject *resolve_host_symbol(const char *module_name, const char *type_name) {
    PyObject *module = PyImport_ImportModule(module_name);
    if (!module) return NULL;
    PyObject *type = PyObject_GetAttrString(module, type_name);
    Py_DECREF(module);
    return type;
}

static PyObject *construct_host_type(const char *module_name, const char *type_name) {
    PyObject *type = resolve_host_symbol(module_name, type_name);
    if (!type) return NULL;
    PyObject *result = PyObject_CallNoArgs(type);
    Py_DECREF(type);
    return result;
}

static PyObject *call_host_two_args(const char *module, const char *name, PyObject *first, PyObject *second) {
    PyObject *callable = resolve_host_symbol(module, name);
    if (!callable) return NULL;
    PyObject *result = PyObject_CallFunctionObjArgs(callable, first, second, NULL);
    Py_DECREF(callable);
    return result;
}

static PyObject *restore_random(PyObject *payload) {
    if (!PyBytes_CheckExact(payload) || PyBytes_GET_SIZE(payload) != 625 * 4) {
        PyErr_SetString(PyExc_ValueError, "invalid random state");
        return NULL;
    }
    PyObject *cls = resolve_host_symbol("random", "Random");
    if (!cls) return NULL;
    PyObject *rng = PyType_GenericAlloc((PyTypeObject *)cls, 0);
    Py_DECREF(cls);
    if (!rng) return NULL;
    PyObject *words = PyTuple_New(625);
    if (!words) { Py_DECREF(rng); return NULL; }
    const char *bytes = PyBytes_AS_STRING(payload);
    for (int i = 0; i < 625; i++) {
        uint32_t word;
        memcpy(&word, bytes + i * 4, sizeof(word));
        PyObject *item = PyLong_FromUnsignedLong(word);
        if (!item) { Py_DECREF(words); Py_DECREF(rng); return NULL; }
        PyTuple_SET_ITEM(words, i, item);
    }
    PyObject *done = PyObject_CallMethod(rng, "setstate", "((iOO))", 3, words, Py_None);
    Py_DECREF(words);
    if (!done) { Py_DECREF(rng); return NULL; }
    Py_DECREF(done);
    return rng;
}

static PyObject *make_native_cache(PyObject *target, PyObject *size, int typed) {
    PyObject *factory = resolve_host_symbol("functools", "lru_cache");
    if (!factory) return NULL;
    PyObject *decorator = PyObject_CallFunctionObjArgs(factory, size, typed ? Py_True : Py_False, NULL);
    Py_DECREF(factory);
    if (!decorator) return NULL;
    PyObject *result = PyObject_CallOneArg(decorator, target);
    Py_DECREF(decorator);
    return result;
}

static PyObject *make_native_partial(PyObject *target) {
    PyObject *partial = resolve_host_symbol("functools", "partial");
    if (!partial) return NULL;
    PyObject *result = PyObject_CallOneArg(partial, target);
    Py_DECREF(partial);
    return result;
}

static int fill_native_partial(PyObject *partial, PyObject *target, PyObject *args,
                               PyObject *keywords, PyObject *attributes) {
    PyObject *state = PyTuple_Pack(4, target, args, keywords, attributes);
    if (!state) return -1;
    PyObject *result = PyObject_CallMethod(partial, "__setstate__", "(O)", state);
    Py_DECREF(state);
    if (!result) return -1;
    Py_DECREF(result);
    return 0;
}

static PyObject *make_native_deque(PyObject *maxlen) {
    PyObject *type = resolve_host_symbol("collections", "deque");
    PyObject *empty = type ? PyTuple_New(0) : NULL;
    PyObject *result = empty ? PyObject_CallFunctionObjArgs(type, empty, maxlen, NULL) : NULL;
    Py_XDECREF(empty);
    Py_XDECREF(type);
    return result;
}

static PyObject *make_native_typevar(const char *kind, PyObject *name, PyObject *constraints, PyObject *bound,
                                    PyObject *default_value, PyObject *module, int covariant,
                                    int contravariant, int infer_variance) {
    PyObject *type = resolve_host_symbol("typing", kind);
    if (!type) return NULL;
    Py_ssize_t length = PyTuple_GET_SIZE(constraints);
    PyObject *args = PyTuple_New(length + 1), *kwargs = NULL, *result = NULL;
    if (!args) goto done;
    PyTuple_SET_ITEM(args, 0, Py_NewRef(name));
    for (Py_ssize_t i = 0; i < length; ++i)
        PyTuple_SET_ITEM(args, i + 1, Py_NewRef(PyTuple_GET_ITEM(constraints, i)));
    kwargs = Py_BuildValue("{s:O,s:O,s:O,s:O,s:O}", "bound", bound, "default", default_value,
                           "covariant", covariant ? Py_True : Py_False,
                           "contravariant", contravariant ? Py_True : Py_False,
                           "infer_variance", infer_variance ? Py_True : Py_False);
    if (!kwargs) goto done;
    result = PyObject_Call(type, args, kwargs);
    if (result && module != Py_None && PyObject_SetAttrString(result, "__module__", module) < 0) Py_CLEAR(result);
done:
    Py_XDECREF(args);
    Py_XDECREF(kwargs);
    Py_DECREF(type);
    return result;
}

static PyObject *resource_path(PyObject *root, const char *relative, int as_path) {
    PyObject *path = PyUnicode_FromFormat("%U/%s", root, relative);
    if (!path || !as_path) return path;
    PyObject *type = resolve_host_symbol("pathlib", "Path");
    PyObject *result = type ? PyObject_CallOneArg(type, path) : NULL;
    Py_XDECREF(type);
    Py_DECREF(path);
    return result;
}

static PyObject *unpack_bytes(const char *data, Py_ssize_t stored, Py_ssize_t length) {
    PyObject *payload = PyBytes_FromStringAndSize(data, stored);
    if (!payload || stored == length) return payload;
    PyObject *decoder = resolve_host_symbol("zlib", "decompress");
    PyObject *raw = decoder ? PyObject_CallOneArg(decoder, payload) : NULL;
    Py_XDECREF(decoder);
    Py_DECREF(payload);
    if (raw && (!PyBytes_CheckExact(raw) || PyBytes_GET_SIZE(raw) != length)) {
        Py_CLEAR(raw);
        PyErr_SetString(PyExc_ValueError, "invalid native payload length");
    }
    return raw;
}

static int materialize_resource(PyObject *root, const char *relative, const char *data,
                                size_t stored, size_t length) {
    PyObject *path = resource_path(root, relative, 0), *encoded = NULL;
    if (!path) return -1;
    int result = -1;
    PyObject *raw = NULL;
    if (stored != length) {
        raw = unpack_bytes(data, stored, length);
        if (!raw) goto done;
        data = PyBytes_AS_STRING(raw);
    }
    if (!PyUnicode_FSConverter(path, &encoded)) goto done;
    const char *filename = PyBytes_AS_STRING(encoded);
    if (!data) {
        if (mkdir(filename, 0700) == 0) result = 0;
    } else {
        FILE *file = fopen(filename, "wb");
        if (file) {
            size_t count = fwrite(data, 1, length, file);
            int error = count == length ? 0 : errno;
            if (fclose(file) == 0 && !error && count == length) result = 0;
            if (error) errno = error;
        }
    }
    if (result < 0) PyErr_SetFromErrnoWithFilenameObject(PyExc_OSError, path);
done:
    Py_XDECREF(raw);
    Py_XDECREF(encoded);
    Py_DECREF(path);
    return result;
}

static PyObject *make_native_type(PyObject *meta, PyObject *name, PyObject *bases,
                                  PyObject *slots, int initialize_abc) {
    PyObject *namespace = PyDict_New();
    if (!namespace) return NULL;
    if (slots && PyDict_SetItemString(namespace, "__slots__", slots) < 0) {
        Py_DECREF(namespace);
        return NULL;
    }
    PyObject *args = PyTuple_Pack(3, name, bases, namespace);
    Py_DECREF(namespace);
    if (!args) return NULL;
    PyObject *type = PyType_Type.tp_new((PyTypeObject *)meta, args, NULL);
    Py_DECREF(args);
    if (type && initialize_abc) {
        PyObject *init = resolve_host_symbol("_abc", "_abc_init");
        PyObject *result = init ? PyObject_CallOneArg(init, type) : NULL;
        Py_XDECREF(init);
        if (!result) Py_CLEAR(type);
        else Py_DECREF(result);
    }
    return type;
}

static PyObject *read_native_descriptor(PyObject *owner, const char *name) {
    PyObject *namespace = PyObject_GetAttrString(owner, "__dict__");
    if (!namespace) return NULL;
    PyObject *result = PyMapping_GetItemString(namespace, name);
    Py_DECREF(namespace);
    return result;
}

static int write_native_type_attr(PyObject *type, PyObject *name, PyObject *value) {
    return PyType_Type.tp_setattro(type, name, value);
}

/* Resolve from the provider's restored state, never from the captured
   process object. The pool holds this temporary reference only until
   dependent weakrefs and registries have been populated. */
static PyObject *restored_target(PyObject *owner, PyObject *path, PyObject *expected, int kind) {
    PyObject *current = Py_NewRef(owner);
    for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(path); ++i) {
        PyObject *step = PyTuple_GET_ITEM(path, i);
        PyObject *op = PyTuple_GET_ITEM(step, 0), *key = PyTuple_GET_ITEM(step, 1);
        PyObject *next = NULL;
        if (PyUnicode_CompareWithASCIIString(op, "attr") == 0)
            next = PyObject_GenericGetAttr(current, key);
        else if (PyUnicode_CompareWithASCIIString(op, "dict") == 0)
            next = PyObject_GenericGetDict(current, NULL);
        else if (PyUnicode_CompareWithASCIIString(op, "key") == 0 && PyDict_CheckExact(current))
            next = PyObject_GetItem(current, key);
        else if (PyUnicode_CompareWithASCIIString(op, "index") == 0 &&
                 (PyList_CheckExact(current) || PyTuple_CheckExact(current) ||
                  strcmp(Py_TYPE(current)->tp_name, "collections.deque") == 0))
            next = PyObject_GetItem(current, key);
        else PyErr_SetString(PyExc_TypeError, "unexpected startup resource container");
        Py_DECREF(current);
        if (!next) return NULL;
        current = next;
    }
    PyObject *subject = kind ? current : (PyObject *)Py_TYPE(current);
    PyObject *label = PyObject_GetAttrString(subject, kind == 2 ? "__qualname__" : "__name__");
    int same = label ? PyObject_RichCompareBool(label, expected, Py_EQ) : -1;
    Py_XDECREF(label);
    if (same != 1 || (kind == 1 && !PyType_Check(current)) ||
        (kind == 2 && !Py_IS_TYPE(current, &linked_function_type) && !PyFunction_Check(current))) {
        Py_DECREF(current);
        if (!PyErr_Occurred()) PyErr_SetString(PyExc_TypeError, "startup weak target changed");
        return NULL;
    }
    return current;
}

static PyObject *make_dead_native_weakref(void) {
    PyObject *name = PyUnicode_FromString("_NativeWeakRefTarget");
    PyObject *bases = PyTuple_New(0);
    PyObject *type = name && bases ? make_native_type((PyObject *)&PyType_Type, name, bases, NULL, 0) : NULL;
    PyObject *target = type ? PyType_GenericAlloc((PyTypeObject *)type, 0) : NULL;
    PyObject *result = target ? PyWeakref_NewRef(target, NULL) : NULL;
    Py_XDECREF(target);
    Py_XDECREF(type);
    Py_XDECREF(bases);
    Py_XDECREF(name);
    return result;
}

static PyObject *build_frozen_set(PyObject *values) {
    if (!values) return NULL;
    PyObject *result = PyFrozenSet_New(values);
    Py_DECREF(values);
    return result;
}

static PyObject *make_native_container(PyTypeObject *owner, PyTypeObject *base) {
    PyObject *args = PyTuple_New(0);
    if (!args) return NULL;
    PyObject *result = base->tp_new(owner, args, NULL);
    Py_DECREF(args);
    return result;
}

static PyObject *make_native_dict_extension(PyObject *type) {
    if (PyType_Check(type)) {
        PyTypeObject *owner = (PyTypeObject *)type;
        if (owner->tp_base == &PyDict_Type &&
            owner->tp_basicsize == PyDict_Type.tp_basicsize &&
            owner->tp_itemsize == PyDict_Type.tp_itemsize &&
            owner->tp_dictoffset == PyDict_Type.tp_dictoffset &&
            owner->tp_weaklistoffset == PyDict_Type.tp_weaklistoffset) {
            return make_native_container(owner, &PyDict_Type);
        }
    }
    PyErr_SetString(PyExc_TypeError, "linked extension no longer has the captured dict layout");
    return NULL;
}

static PyObject *resolve_linked_symbol(const char *module, const char *name) {
    PyObject *bindings = PySys_GetObject("_tgpkhot_native_modules");
    PyObject *owner = bindings && PyDict_CheckExact(bindings) ? PyDict_GetItemString(bindings, module) : NULL;
    if (owner) return name ? PyObject_GetAttrString(owner, name) : Py_NewRef(owner);
    PyErr_Format(PyExc_ImportError, "TGPKHOT extension %s is missing from the artifact", module);
    return NULL;
}

static PyObject *linked_symbol_type(const char *module, const char *name) {
    PyObject *symbol = resolve_linked_symbol(module, name);
    if (!symbol) return NULL;
    PyObject *type = PyObject_Type(symbol);
    Py_DECREF(symbol);
    return type;
}

static PyObject *registered_native_type(const char *protocol, const char *module, const char *name) {
    PyObject *owner = resolve_host_symbol("collections.abc", protocol);
    if (!owner) return NULL;
    PyObject *dump = resolve_host_symbol("abc", "_get_dump");
    PyObject *state = dump ? PyObject_CallOneArg(dump, owner) : NULL;
    Py_XDECREF(dump);
    Py_DECREF(owner);
    if (!state) return NULL;
    PyObject *registry = PySequence_GetItem(state, 0);
    Py_DECREF(state);
    if (!registry) return NULL;
    PyObject *it = PyObject_GetIter(registry);
    Py_DECREF(registry);
    if (!it) return NULL;
    PyObject *ref, *found = NULL;
    while ((ref = PyIter_Next(it))) {
        PyObject *type = NULL;
        int live = PyWeakref_GetRef(ref, &type);
        Py_DECREF(ref);
        if (live < 0) break;
        if (!live) continue;
        if (Py_IS_TYPE(type, &PyType_Type)) {
            PyObject *mod = PyObject_GetAttrString(type, "__module__");
            PyObject *qual = PyObject_GetAttrString(type, "__qualname__");
            int matches = mod && qual && PyUnicode_Check(mod) && PyUnicode_Check(qual)
                && PyUnicode_CompareWithASCIIString(mod, module) == 0
                && PyUnicode_CompareWithASCIIString(qual, name) == 0;
            Py_XDECREF(mod);
            Py_XDECREF(qual);
            if (matches && found) PyErr_SetString(PyExc_ImportError, "ambiguous native type");
            else if (matches) found = Py_NewRef(type);
        }
        Py_DECREF(type);
        if (PyErr_Occurred()) break;
    }
    Py_DECREF(it);
    if (PyErr_Occurred()) Py_CLEAR(found);
    else if (!found) PyErr_Format(PyExc_ImportError, "missing native type %s.%s", module, name);
    return found;
}

static PyObject *construct_linked_instance(PyObject *type, PyObject *args) {
    PyObject *value = PyObject_CallObject(type, args);
    if (value && Py_TYPE(value) != (PyTypeObject *)type) {
        PyErr_SetString(PyExc_TypeError, "linked native constructor returned a different type");
        Py_CLEAR(value);
    }
    return value;
}

static int write_instance_dict(PyObject *object, PyObject *key, PyObject *value) {
    PyObject *dict = PyObject_GenericGetDict(object, NULL);
    if (!dict) return -1;
    int result = PyDict_SetItem(dict, key, value);
    Py_DECREF(dict);
    return result;
}

static int write_instance_slot(PyObject *object, PyObject *owner, PyObject *key, PyObject *value) {
    PyObject *descriptor = PyObject_GetAttr(owner, key);
    if (!descriptor) return -1;
    descrsetfunc setter = Py_TYPE(descriptor)->tp_descr_set;
    int result = -1;
    if (setter) result = setter(descriptor, object, value);
    else PyErr_SetString(PyExc_SystemError, "native startup slot has no setter");
    Py_DECREF(descriptor);
    return result;
}

static PyObject *load_cell(PyObject *cell, const char *name) {
    PyObject *value = PyCell_Get(cell);
    if (!value && !PyErr_Occurred())
        PyErr_Format(PyExc_NameError, "cannot access free variable '%s' where it is not associated with a value", name);
    return value;
}

static PyObject *call_static_body(Frame *f, PyMethodDef *body, PyObject *mapping) {
    PyObject *env = PyTuple_Pack(4, f->module, Py_None, Py_None, Py_None);
    if (!env) return NULL;
    PyObject *callable = PyCFunction_NewEx(body, env, NULL);
    Py_DECREF(env);
    if (!callable) return NULL;
    PyObject *result = PyObject_CallOneArg(callable, mapping);
    Py_DECREF(callable);
    return result;
}

typedef struct {
    unsigned long thread;
    int ready;
    PyMutex lock;
} UnitState;

/* The supported CPython build holds the GIL except while waiting. A
   circular import across threads must see a partially initialized module
   instead of waiting for its own initializer to return. */
typedef struct UnitWait {
    unsigned long thread;
    UnitState *unit;
    struct UnitWait *next;
} UnitWait;
static UnitWait *unit_waiters;

static int lock_unit(UnitState *unit, unsigned long thread) {
    unsigned long owner = unit->thread;
    while (owner) {
        if (owner == thread) return 0;
        UnitWait *wait = unit_waiters;
        while (wait && wait->thread != owner) wait = wait->next;
        if (!wait) break;
        owner = wait->unit->thread;
    }
    UnitWait wait = {thread, unit, unit_waiters};
    unit_waiters = &wait;
    PyMutex_Lock(&unit->lock);
    UnitWait **link = &unit_waiters;
    while (*link != &wait) link = &(*link)->next;
    *link = wait.next;
    return 1;
}

/* A source unit has a compiled initializer and a private namespace per
   artifact instance. Recursion sees the partially populated dictionary. */
static PyObject *initialize_unit(Frame *f, PyMethodDef *body, PyObject *module,
                                 PyObject *name, PyObject *package, PyObject *origin, UnitState *state) {
    unsigned long thread = PyThread_get_thread_ident();
    if (state->ready || state->thread == thread) return Py_NewRef(module);
    PyObject *ns = PyModule_GetDict(module);
    if (!ns) return NULL;
    if (!lock_unit(state, thread)) return Py_NewRef(module);
    if (state->ready) {
        PyMutex_Unlock(&state->lock);
        return Py_NewRef(module);
    }
    state->thread = thread;
    PyObject *result = NULL;
    if (PyDict_SetItemString(ns, "__name__", name) == 0 &&
        PyDict_SetItemString(ns, "__package__", package) == 0 &&
        PyDict_SetItemString(ns, "__file__", origin) == 0)
        result = call_static_body(f, body, ns);
    if (!result) {
        PyObject *exception = PyErr_GetRaisedException();
        PyDict_Clear(ns);
        state->thread = 0;
        PyMutex_Unlock(&state->lock);
        PyErr_SetRaisedException(exception);
        return NULL;
    }
    Py_DECREF(result);
    state->ready = 1;
    state->thread = 0;
    PyMutex_Unlock(&state->lock);
    return Py_NewRef(module);
}

static PyObject *snapshot_locals(Frame *f, PyObject *names, PyObject *cells) {
    PyObject *mapping = PyDict_New();
    if (!mapping) return NULL;
    for (Py_ssize_t i = 0; i < f->locals; ++i) {
        PyObject *key = PyTuple_GET_ITEM(names, i);
        PyObject *value = f->values[i];
        if (!value || key == Py_None) continue;
        if (PyBytes_AS_STRING(cells)[i]) {
            if (!PyCell_Check(value)) {
                PyErr_SetString(PyExc_RuntimeError, "invalid cell layout");
                Py_DECREF(mapping);
                return NULL;
            }
            value = PyCell_GET(value);
        }
        if (value && PyDict_SetItem(mapping, key, value) < 0) {
            Py_DECREF(mapping);
            return NULL;
        }
    }
    return mapping;
}

static PyObject *frame_super(Frame *f, Py_ssize_t index, int cell) {
    PyObject *receiver = f->values[0], *owner = f->values[index];
    if (cell && receiver) receiver = PyCell_GET(receiver);
    if (!receiver || !owner || !PyCell_GET(owner)) {
        PyErr_SetString(PyExc_RuntimeError, "super(): missing receiver or __class__");
        return NULL;
    }
    return PyObject_CallFunctionObjArgs((PyObject *)&PySuper_Type, PyCell_GET(owner), receiver, NULL);
}

static PyObject *read_attr(Frame *f, PyObject *name) {
    PyObject *object = pop(f);
    PyObject *value = PyObject_GetAttr(object, name);
    Py_DECREF(object);
    return value;
}

static int write_attr(Frame *f, PyObject *name) {
    PyObject *object = pop(f);
    PyObject *value = pop(f);
    int result = PyObject_SetAttr(object, name, value);
    Py_DECREF(object);
    Py_DECREF(value);
    return result;
}

static int write_item(Frame *f) {
    PyObject *key = pop(f);
    PyObject *object = pop(f);
    PyObject *value = pop(f);
    int result = PyObject_SetItem(object, key, value);
    Py_DECREF(key);
    Py_DECREF(object);
    Py_DECREF(value);
    return result;
}

static PyObject *format_simple(PyObject *item) {
    return PyObject_Format(item, NULL);
}

static PyObject *join_strings(Frame *f, Py_ssize_t count) {
    PyObject *parts = sequence(f, count, 0);
    if (!parts) return NULL;
    PyObject *sep = PyUnicode_FromString("");
    PyObject *result = sep ? PyUnicode_Join(sep, parts) : NULL;
    Py_XDECREF(sep);
    Py_DECREF(parts);
    return result;
}

static int contains_item(Frame *f) {
    PyObject *collection = pop(f), *item = pop(f);
    int result = PySequence_Contains(collection, item);
    Py_DECREF(collection);
    Py_DECREF(item);
    return result;
}

static PyObject *build_set(Frame *f, Py_ssize_t count) {
    PyObject *items = sequence(f, count, 0);
    if (!items) return NULL;
    PyObject *result = PySet_New(items);
    Py_DECREF(items);
    return result;
}

static int set_update(PyObject *target, PyObject *items) {
    PyObject *result = PyObject_CallMethod(target, "update", "(O)", items);
    if (!result) return -1;
    Py_DECREF(result);
    return 0;
}

static int merge_keywords(PyObject *target, PyObject *mapping) {
    PyObject *keys = PyMapping_Keys(mapping);
    if (!keys) {
        if (PyErr_ExceptionMatches(PyExc_AttributeError))
            PyErr_Format(PyExc_TypeError, "argument after ** must be a mapping, not %.200s", Py_TYPE(mapping)->tp_name);
        return -1;
    }
    for (Py_ssize_t i = 0; i < PyList_GET_SIZE(keys); ++i) {
        PyObject *key = PyList_GET_ITEM(keys, i);
        int found = PyDict_Contains(target, key);
        if (found) {
            if (found > 0) PyErr_Format(PyExc_TypeError, "multiple values for keyword argument '%S'", key);
            Py_DECREF(keys);
            return -1;
        }
        PyObject *item = PyObject_GetItem(mapping, key);
        int error = item ? PyDict_SetItem(target, key, item) : -1;
        Py_XDECREF(item);
        if (error < 0) {
            Py_DECREF(keys);
            return -1;
        }
    }
    Py_DECREF(keys);
    return 0;
}

static PyObject *call_expanded(Frame *f, int keywords) {
    PyObject *kw = keywords ? pop(f) : NULL;
    PyObject *args = pop(f);
    PyObject *receiver = pop(f), *fn = pop(f);
    PyObject *pos = PySequence_Tuple(args);
    PyObject *result = NULL;
    if (receiver) {
        PyErr_SetString(PyExc_SystemError, "unexpected expanded call receiver");
    } else if (pos) {
        result = PyObject_Call(fn, pos, kw);
    }
    Py_XDECREF(pos);
    Py_XDECREF(receiver);
    Py_DECREF(fn);
    Py_DECREF(args);
    Py_XDECREF(kw);
    return result;
}

static PyObject *make_slice(Frame *f, int size) {
    PyObject *step = size == 3 ? pop(f) : NULL;
    PyObject *end = pop(f), *start = pop(f);
    PyObject *result = PySlice_New(start, end, step);
    Py_XDECREF(step);
    Py_DECREF(end);
    Py_DECREF(start);
    return result;
}

static PyObject *super_attr(Frame *f, PyObject *name, int explicit_args) {
    PyObject *self = pop(f), *cls = pop(f), *type = pop(f);
    PyObject *parent = explicit_args || type == (PyObject *)&PySuper_Type
        ? PyObject_CallFunctionObjArgs(type, cls, self, NULL) : PyObject_CallNoArgs(type);
    Py_DECREF(type);
    Py_DECREF(cls);
    Py_DECREF(self);
    if (!parent) return NULL;
    PyObject *result = PyObject_GetAttr(parent, name);
    Py_DECREF(parent);
    return result;
}

static int import_exports(PyObject *target, PyObject *source) {
    PyObject *names = PyObject_GetAttrString(source, "__all__");
    int explicit_names = names != NULL;
    if (!names && PyErr_ExceptionMatches(PyExc_AttributeError)) {
        PyErr_Clear();
        PyObject *dict = PyModule_GetDict(source);
        if (dict) names = PyDict_Keys(dict);
    }
    if (!names) return -1;
    PyObject *it = PyObject_GetIter(names);
    Py_DECREF(names);
    if (!it) return -1;
    PyObject *key;
    while ((key = PyIter_Next(it))) {
        if (!PyUnicode_Check(key)) {
            Py_DECREF(key);
            PyErr_SetString(PyExc_TypeError, "module export must be a string");
            break;
        }
        if (explicit_names || !PyUnicode_GET_LENGTH(key) || PyUnicode_ReadChar(key, 0) != '_') {
            PyObject *item = PyObject_GetAttr(source, key);
            int status = item ? PyObject_SetItem(target, key, item) : -1;
            Py_XDECREF(item);
            if (status < 0) { Py_DECREF(key); break; }
        }
        Py_DECREF(key);
    }
    Py_DECREF(it);
    return PyErr_Occurred() ? -1 : 0;
}

static PyObject *import_member_with_hook(PyObject *program, PyObject *module,
                                         PyObject *name, const char *symbol) {
    PyObject *item = PyObject_GetAttr(module, name);
    if (!item && symbol && PyErr_ExceptionMatches(PyExc_AttributeError) &&
        !PyDict_GetItemString(PyModule_GetDict(module), "__getattr__")) {
        PyErr_Clear();
        PyObject *hook = PyObject_GetAttrString(program, symbol);
        if (!hook) return NULL;
        item = PyObject_CallOneArg(hook, name);
        Py_DECREF(hook);
    }
    if (item || !PyErr_ExceptionMatches(PyExc_AttributeError)) return item;
    PyErr_Clear();
    PyObject *owner = PyModule_GetNameObject(module);
    if (owner) {
        PyErr_Format(PyExc_ImportError, "cannot import name '%U' from '%U'", name, owner);
        Py_DECREF(owner);
    }
    return NULL;
}

static PyObject *import_member(PyObject *module, PyObject *name) {
    return import_member_with_hook(NULL, module, name, NULL);
}

static void missing_module(PyObject *name) {
    PyObject *message = PyUnicode_FromFormat("No module named '%U'", name);
    if (!message) return;
    PyObject *exc = PyObject_CallOneArg(PyExc_ModuleNotFoundError, message);
    Py_DECREF(message);
    if (!exc) return;
    if (PyObject_SetAttrString(exc, "name", name) == 0)
        PyErr_SetObject(PyExc_ModuleNotFoundError, exc);
    Py_DECREF(exc);
}

static PyObject *host_import(Frame *f, PyObject *module) {
    PyObject *from = pop(f), *level = pop(f);
    PyObject *result = NULL;
    if (PyLong_AsLong(level) == 0)
        result = PyImport_ImportModuleLevelObject(module, NULL, NULL, from, 0);
    else if (!PyErr_Occurred())
        PyErr_SetString(PyExc_ImportError, "relative import requires a linked namespace");
    Py_DECREF(from);
    Py_DECREF(level);
    return result;
}

/* Special methods bypass the instance dictionary and __getattribute__. */
static PyObject *special_method(PyObject *obj, const char *name) {
    PyTypeObject *cls = Py_TYPE(obj);
    PyObject *mro = cls->tp_mro;
    for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(mro); i++) {
        PyTypeObject *owner = (PyTypeObject *)PyTuple_GET_ITEM(mro, i);
        PyObject *descriptor = PyDict_GetItemString(PyType_GetDict(owner), name);
        if (!descriptor) continue;
        Py_INCREF(descriptor);
        descrgetfunc get = Py_TYPE(descriptor)->tp_descr_get;
        if (!get) return descriptor;
        PyObject *method = get(descriptor, obj, (PyObject *)cls);
        Py_DECREF(descriptor);
        return method;
    }
    PyErr_Format(PyExc_TypeError, "missing context manager method %s", name);
    return NULL;
}

static int enter_manager(Frame *f, int asynchronous) {
    PyObject *obj = pop(f);
    PyObject *enter = special_method(obj, asynchronous ? "__aenter__" : "__enter__");
    PyObject *exit = enter ? special_method(obj, asynchronous ? "__aexit__" : "__exit__") : NULL;
    Py_DECREF(obj);
    PyObject *result = exit ? PyObject_CallNoArgs(enter) : NULL;
    Py_XDECREF(enter);
    if (!result) {
        Py_XDECREF(exit);
        return -1;
    }
    push(f, exit);
    return push(f, result);
}

static PyObject *exit_manager(Frame *f) {
    PyObject *error = peek(f, 1), *exit = peek(f, 4);
    PyObject *trace = PyException_GetTraceback(error);
    PyObject *result = PyObject_CallFunctionObjArgs(
        exit, (PyObject *)Py_TYPE(error), error, trace ? trace : Py_None, NULL);
    Py_XDECREF(trace);
    return result;
}

static PyObject *make_tuple_subtype(PyObject *type, PyObject *items) {
    if (!items) return NULL;
    PyObject *args = PyTuple_Pack(1, items);
    Py_DECREF(items);
    if (!args) return NULL;
    PyObject *result = PyTuple_Type.tp_new((PyTypeObject *)type, args, NULL);
    Py_DECREF(args);
    return result;
}

static PyObject *bind_descriptor(PyObject *descriptor, PyObject *receiver) {
    descrgetfunc get = Py_TYPE(descriptor)->tp_descr_get;
    if (!get) {
        PyErr_SetString(PyExc_TypeError, "linked descriptor lost its binding protocol");
        return NULL;
    }
    return get(descriptor, receiver, (PyObject *)Py_TYPE(receiver));
}

static PyObject *build_union(PyObject *args) {
    if (!args) return NULL;
    PyObject *result = Py_NewRef(PyTuple_GET_ITEM(args, 0));
    for (Py_ssize_t i = 1; result && i < PyTuple_GET_SIZE(args); i++)
        Py_SETREF(result, PyNumber_Or(result, PyTuple_GET_ITEM(args, i)));
    Py_DECREF(args);
    return result;
}

static PyObject *async_next(PyObject *iterator) {
    PyAsyncMethods *methods = Py_TYPE(iterator)->tp_as_async;
    if (!methods || !methods->am_anext) {
        PyErr_SetString(PyExc_TypeError, "async iterator missing __anext__");
        return NULL;
    }
    PyObject *item = methods->am_anext(iterator);
    return item ? awaitable(item) : NULL;
}

static PyObject *global_store_mapping(PyObject *ns) {
    PyObject *override = PyDict_GetItemString(ns, "globals");
    return override ? PyObject_CallNoArgs(override) : Py_NewRef(ns);
}

static PyObject *read_global(PyObject *ns, PyObject *key, PyObject *fallback) {
    PyObject *value = PyDict_GetItemWithError(ns, key);
    if (value) return Py_NewRef(value);
    if (PyErr_Occurred()) return NULL;
    if (fallback) return Py_NewRef(fallback);
    PyErr_Format(PyExc_NameError, "name '%U' is not defined", key);
    return NULL;
}

static int ensure_annotations(PyObject *ns) {
    PyObject *annotations = PyMapping_GetItemString(ns, "__annotations__");
    if (annotations) { Py_DECREF(annotations); return 0; }
    if (!PyErr_ExceptionMatches(PyExc_KeyError)) return -1;
    PyErr_Clear();
    annotations = PyDict_New();
    if (!annotations) return -1;
    int status = PyMapping_SetItemString(ns, "__annotations__", annotations);
    Py_DECREF(annotations);
    return status;
}

static int delete_local_name(PyObject *ns, PyObject *key) {
    int status = PyObject_DelItem(ns, key);
    if (status < 0 && PyErr_ExceptionMatches(PyExc_KeyError))
        PyErr_Format(PyExc_NameError, "name '%U' is not defined", key);
    return status;
}

static PyObject *read_module_name(PyObject *local, PyObject *ns, PyObject *key, PyObject *fallback) {
    if (local != ns) {
        PyObject *item = PyObject_GetItem(local, key);
        if (item || !PyErr_ExceptionMatches(PyExc_KeyError)) return item;
        PyErr_Clear();
    }
    return read_global(ns, key, fallback);
}

static int delete_global(PyObject *ns, PyObject *key) {
    int status = PyDict_DelItem(ns, key);
    if (status < 0 && PyErr_ExceptionMatches(PyExc_KeyError))
        PyErr_Format(PyExc_NameError, "name '%U' is not defined", key);
    return status;
}

static PyObject *build_class_native(PyObject *module, PyObject *args, PyObject *kw) {
    if (PyTuple_GET_SIZE(args) < 2 || !Py_IS_TYPE(PyTuple_GET_ITEM(args, 0), &linked_function_type)) {
        PyErr_SetString(PyExc_TypeError, "expected a compiled class body and name");
        return NULL;
    }
    PyObject *body = PyTuple_GET_ITEM(args, 0), *name = PyTuple_GET_ITEM(args, 1);
    PyObject *original = PyTuple_GetSlice(args, 2, PyTuple_GET_SIZE(args));
    PyObject *resolve = original ? resolve_host_symbol("types", "resolve_bases") : NULL;
    PyObject *bases = resolve ? PyObject_CallOneArg(resolve, original) : NULL;
    PyObject *prepare = bases ? resolve_host_symbol("types", "prepare_class") : NULL;
    PyObject *info = prepare ? PyObject_CallFunctionObjArgs(prepare, name, bases, kw ? kw : Py_None, NULL) : NULL;
    PyObject *cell = NULL, *arguments = NULL, *cls = NULL;
    if (!info) goto done;
    PyObject *meta = PyTuple_GET_ITEM(info, 0), *ns = PyTuple_GET_ITEM(info, 1);
    cell = PyObject_CallOneArg(body, ns);
    if (!cell) goto done;
    if (bases != original && PyMapping_SetItemString(ns, "__orig_bases__", original) < 0) goto done;
    arguments = PyTuple_Pack(3, name, bases, ns);
    if (!arguments) goto done;
    cls = PyObject_Call(meta, arguments, PyTuple_GET_ITEM(info, 2));
    if (cls && PyType_Check(cls) && PyCell_Check(cell) && PyCell_GET(cell) != cls) {
        PyErr_SetString(PyCell_GET(cell) ? PyExc_TypeError : PyExc_RuntimeError,
                        "metaclass did not propagate __classcell__");
        Py_CLEAR(cls);
    }
done:
    Py_XDECREF(original);
    Py_XDECREF(resolve);
    Py_XDECREF(bases);
    Py_XDECREF(prepare);
    Py_XDECREF(info);
    Py_XDECREF(cell);
    Py_XDECREF(arguments);
    return cls;
}

static PyMethodDef class_builder = {
    "__build_class__", (PyCFunction)(void (*)(void))build_class_native, METH_VARARGS | METH_KEYWORDS, NULL
};

static PyObject *read_class_name(PyObject *ns, PyObject *key, PyObject *fallback, PyObject *cell) {
    PyObject *value = PyObject_GetItem(ns, key);
    if (value || !PyErr_ExceptionMatches(PyExc_KeyError)) return value;
    PyErr_Clear();
    if (cell) return load_cell(cell, PyUnicode_AsUTF8(key));
    if (fallback) return Py_NewRef(fallback);
    PyErr_Format(PyExc_NameError, "name '%U' is not defined", key);
    return NULL;
}

static int unpack_extended(Frame *f, Py_ssize_t before, Py_ssize_t after) {
    PyObject *source = pop(f);
    PyObject *it = PyObject_GetIter(source);
    Py_DECREF(source);
    if (!it) return -1;
    PyObject *prefix = PyList_New(0), *rest = NULL;
    if (!prefix) goto failed;
    for (Py_ssize_t i = 0; i < before; ++i) {
        PyObject *item = PyIter_Next(it);
        if (!item) {
            if (!PyErr_Occurred())
                PyErr_Format(PyExc_ValueError, "not enough values to unpack (expected at least %zd, got %zd)", before+after, i);
            goto failed;
        }
        int status = PyList_Append(prefix, item);
        Py_DECREF(item);
        if (status < 0) goto failed;
    }
    rest = PySequence_List(it);
    if (!rest) goto failed;
    Py_ssize_t count = PyList_GET_SIZE(rest);
    if (count < after) {
        PyErr_Format(PyExc_ValueError, "not enough values to unpack (expected at least %zd, got %zd)", before+after, before+count);
        goto failed;
    }
    for (Py_ssize_t i = count; i > count-after; --i)
        push(f, Py_NewRef(PyList_GET_ITEM(rest, i-1)));
    if (after && PyList_SetSlice(rest, count-after, count, NULL) < 0) goto failed;
    push(f, rest);
    for (Py_ssize_t i = before; i > 0; --i)
        push(f, Py_NewRef(PyList_GET_ITEM(prefix, i-1)));
    Py_DECREF(prefix);
    Py_DECREF(it);
    return 0;
failed:
    Py_XDECREF(prefix);
    Py_XDECREF(rest);
    Py_DECREF(it);
    return -1;
}
