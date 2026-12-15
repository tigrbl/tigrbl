/* CPython 3.13, Modules/_functoolsmodule.c. The build probe and the native
   restore path share this ABI check. Only object references cross the snapshot
   boundary, never addresses, process hashes or links. */
#include <Python.h>
#if PY_MAJOR_VERSION != 3 || PY_MINOR_VERSION != 13 || defined(Py_GIL_DISABLED)
#error Cache transfer requires GIL-enabled CPython 3.13
#endif

typedef struct CacheNode {
    PyObject_HEAD
    struct CacheNode *older, *newer;
    Py_hash_t hash;
    PyObject *key, *result;
} CacheNode;

typedef struct {
    CacheNode sentinel;
    void *dispatch;
    int typed;
    PyObject *mapping;
    Py_ssize_t hits;
    PyObject *target;
    Py_ssize_t limit, misses;
    PyObject *separator;
    PyTypeObject *node_type;
    PyObject *info_type, *attributes, *weakrefs;
} CacheLayout;

static CacheLayout *checked_cache(PyObject *obj, PyObject *target, Py_ssize_t limit, int typed) {
    if (Py_TYPE(obj)->tp_basicsize == sizeof(CacheLayout) &&
        !strcmp(Py_TYPE(obj)->tp_name, "functools._lru_cache_wrapper")) {
        CacheLayout *c = (CacheLayout *)obj;
        if (c->target == target && c->typed == typed && c->limit == limit &&
            c->mapping && PyDict_CheckExact(c->mapping) && c->separator &&
            c->node_type && c->node_type->tp_basicsize == sizeof(CacheNode) &&
            !strcmp(c->node_type->tp_name, "functools._lru_list_elem")) return c;
    }
    PyErr_SetString(PyExc_RuntimeError, "incompatible CPython cache layout or policy");
    return NULL;
}

#ifdef TGPKHOT_SNAPSHOT
PyObject *snapshot_cache(PyObject *obj, PyObject *target, Py_ssize_t limit, int typed) {
    CacheLayout *c = checked_cache(obj, target, limit, typed);
    if (!c) return NULL;
    Py_ssize_t n = PyDict_GET_SIZE(c->mapping);
    PyObject *items = PyTuple_New(2 * n);
    if (!items) return NULL;
    /* No allocations, hashing or Python calls while traversing the list. */
    if (n != PyDict_GET_SIZE(c->mapping)) goto changed;
    if (limit < 0) {
        Py_ssize_t pos = 0, i = 0;
        PyObject *key, *result;
        while (PyDict_Next(c->mapping, &pos, &key, &result)) {
            PyTuple_SET_ITEM(items, i++, Py_NewRef(key));
            PyTuple_SET_ITEM(items, i++, Py_NewRef(result));
        }
    } else {
        CacheNode *prev = &c->sentinel;
        for (Py_ssize_t i = 0; i < n; i++) {
            CacheNode *node = prev->newer;
            if (!node || node == &c->sentinel || Py_TYPE(node) != c->node_type ||
                node->older != prev || !node->key || !node->result) goto changed;
            PyTuple_SET_ITEM(items, 2*i, Py_NewRef(node->key));
            PyTuple_SET_ITEM(items, 2*i + 1, Py_NewRef(node->result));
            prev = node;
        }
        if (prev->newer != &c->sentinel || c->sentinel.older != prev) goto changed;
    }
    return Py_BuildValue("nnON", c->hits, c->misses, c->separator, items);
changed:
    Py_DECREF(items);
    PyErr_SetString(PyExc_RuntimeError, "cache changed during snapshot");
    return NULL;
}
#else
PyAPI_FUNC(int) _PyDict_SetItem_KnownHash(PyObject *, PyObject *, PyObject *, Py_hash_t);

static int restore_cache(PyObject *obj, PyObject *target, Py_ssize_t limit, int typed,
                         Py_ssize_t hits, Py_ssize_t misses, PyObject *entries) {
    CacheLayout *c = checked_cache(obj, target, limit, typed);
    if (!c) return -1;
    Py_ssize_t n = PyTuple_GET_SIZE(entries);
    if (PyDict_GET_SIZE(c->mapping) || c->hits || c->misses || (limit >= 0 && n > limit)) {
        PyErr_SetString(PyExc_RuntimeError, "cache modified before restoration");
        return -1;
    }
    for (Py_ssize_t i = 0; i < n; i++) {
        PyObject *row = PyTuple_GET_ITEM(entries, i);
        PyObject *key = PyTuple_GET_ITEM(row, 0), *result = PyTuple_GET_ITEM(row, 1);
        Py_ssize_t marker = PyLong_AsSsize_t(PyTuple_GET_ITEM(row, 2));
        if (PyErr_Occurred()) return -1;
        if (marker >= 0) {
            Py_ssize_t count = PyTuple_GET_SIZE(key);
            PyObject *copy = PyTuple_New(count);
            if (!copy) return -1;
            for (Py_ssize_t j = 0; j < count; j++) {
                PyTuple_SET_ITEM(copy, j, Py_NewRef(j == marker ? c->separator : PyTuple_GET_ITEM(key, j)));
            }
            key = copy;
        } else Py_INCREF(key);
        Py_hash_t hash = PyObject_Hash(key);
        if (hash == -1) { Py_DECREF(key); return -1; }
        int present = PyDict_Contains(c->mapping, key);
        if (present != 0) {
            Py_DECREF(key);
            if (present > 0) PyErr_SetString(PyExc_RuntimeError, "duplicate relocated cache key");
            return -1;
        }
        if (limit < 0) {
            int status = _PyDict_SetItem_KnownHash(c->mapping, key, result, hash);
            Py_DECREF(key);
            if (status < 0) return -1;
        } else {
            CacheNode *node = PyObject_New(CacheNode, c->node_type);
            if (!node) { Py_DECREF(key); return -1; }
            node->key = key;
            node->result = Py_NewRef(result);
            node->hash = hash;
            if (_PyDict_SetItem_KnownHash(c->mapping, key, (PyObject *)node, hash) < 0) {
                Py_DECREF(node);
                return -1;
            }
            node->older = c->sentinel.older;
            node->newer = &c->sentinel;
            node->older->newer = node;
            c->sentinel.older = node;
            /* The recency list takes the allocation reference. CPython
               drops the dictionary reference first, then walks the list
               and decrefs each node separately in lru_cache_clear_list. */
        }
        if (PyDict_GET_SIZE(c->mapping) != i + 1) {
            PyErr_SetString(PyExc_RuntimeError, "cache keys changed identity during relocation");
            return -1;
        }
    }
    c->hits = hits;
    c->misses = misses;
    return 0;
}
#endif
