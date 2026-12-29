// The Python side of an extension, and the only code that uses Python.h. Stable ABI, Python 3.11 and later.
//
// Blood sees Python objects as handles into a table of references kept here for each call. The table is released
// when the call returns, also after a trap, so Blood code can neither leak a reference nor use one too late. It is a
// stack: `bpy_release` drops an object and all that came after it.
// While Blood runs, no Python exception is pending: a failure is kept in the frame until the call returns.
#define PY_SSIZE_T_CLEAN
#define Py_LIMITED_API 0x030b0000
#include <Python.h>
#include <math.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

// Made by the build: one entry point for the whole extension, and Blood's runtime hooks.
extern uint64_t brongersmai_dispatch(uint64_t operation, uint64_t arguments);
extern int32_t blood_last_trap_code(void);
extern const char *blood_last_trap_msg(void);

// Only the module's init function is visible outside the extension.
#pragma GCC visibility push(hidden)

typedef struct {
    PyObject *name;      // interned
    PyObject *fallback;  // NULL when the argument is required
} Parameter;

// The state of one Python function. It lives in a module object of its own, which is the function's `self`: Python
// can pickle a built-in function only by name, and it does that when `self` is a module.
typedef struct {
    PyMethodDef method;
    uint64_t operation;
    Parameter *parameters;
    size_t count, only_positional, positional;
    size_t rest, named;  // the parameters that take all other arguments, or NOWHERE
    PyObject *errors;  // the module's exception classes, in the order the derive numbered them
    PyObject *trap;    // the BloodTrap class
    PyObject *spec;    // the bytes that hold every C string here
} Function;

typedef struct {
    PyObject *type, *value, *trace;
} Error;

enum { INLINE_REFERENCES = 16, INDEX_BITS = 24, SPEC_OPERATION = -1 };
#define NOWHERE SIZE_MAX

// A handle is a reference's generation and its index in the frame. What takes the place of a released reference is of
// a later generation, so an old handle never finds it.
typedef struct {
    PyObject *object;
    uint64_t generation;
} Reference;

// One call into Blood.
typedef struct Frame {
    struct Frame *outer;
    const Function *function;
    PyThreadState *released;  // set while the GIL is released
    bool misused;             // Python was used while the GIL was released
    Error error;
    uint64_t generation;  // of the references it gets next
    size_t used, room;
    Reference *references;
    Reference inline_references[INLINE_REFERENCES];
} Frame;

static _Thread_local Frame *top;

// Generations start again after a trillion, from 1, so that no handle is 0.
static uint64_t next_generation(void) {
    static uint64_t generation;  // guarded by the GIL
    return generation = generation % (UINT64_MAX >> INDEX_BITS) + 1;
}

static void keep_error(void) {
    Error old = top->error;
    PyErr_Fetch(&top->error.type, &top->error.value, &top->error.trace);
    Py_XDECREF(old.type);
    Py_XDECREF(old.value);
    Py_XDECREF(old.trace);
}

// Whether the GIL is held. (Always on a thread with a call: Blood refuses `py.Python` in a forked task.)
static bool may_use_python(void) {
    if (top->released) top->misused = true;
    return !top->released;
}

static bool grow(Frame *frame, size_t room) {
    Reference *references = room >> INDEX_BITS ? NULL : PyMem_Calloc(room, sizeof *references);
    if (!references) {
        PyErr_NoMemory();
        return false;
    }
    memcpy(references, frame->references, frame->used * sizeof *references);
    if (frame->references != frame->inline_references) PyMem_Free(frame->references);
    frame->references = references;
    frame->room = room;
    return true;
}

// Give a new reference to the current frame. Returns its handle, or 0 with the error kept.
static uint64_t own(PyObject *object) {
    if (!object || (top->used == top->room && !grow(top, top->room * 2))) {
        Py_XDECREF(object);
        keep_error();
        return 0;
    }
    top->references[top->used] = (Reference){object, top->generation};
    return top->generation << INDEX_BITS | top->used++;
}

static size_t index_of(uint64_t handle) { return handle & ((1 << INDEX_BITS) - 1); }

// The object behind a handle, borrowed, or NULL with the error kept.
static PyObject *object_of(uint64_t handle) {
    size_t index = index_of(handle);
    if (index < top->used && handle >> INDEX_BITS == top->references[index].generation) {
        return top->references[index].object;
    }
    PyErr_SetString(PyExc_ReferenceError, "Blood used a Python object after the call or frame it belonged to");
    keep_error();
    return NULL;
}

// The object behind a handle, or NULL with the error kept when it is stale or the GIL is released.
static PyObject *usable(uint64_t handle) { return may_use_python() ? object_of(handle) : NULL; }

// What a value is, for `py.internal.load` in convert.blood, which has the same numbers.
enum { FAILED, NONE, BOOL, INT, UINT, HUGE_INT, FLOAT, STR, BYTES, OTHER };

static uint32_t load_int(PyObject *object, uint64_t *word) {
    int overflow;
    long long value = PyLong_AsLongLongAndOverflow(object, &overflow);
    if (!overflow) {
        *word = (uint64_t)value;
        return INT;
    }
    if (overflow > 0) {
        *word = PyLong_AsUnsignedLongLong(object);
        if (!PyErr_Occurred()) return UINT;
        PyErr_Clear();
    }
    double wide = PyLong_AsDouble(object);
    if (PyErr_Occurred()) {
        PyErr_Clear();
        wide = overflow > 0 ? INFINITY : -INFINITY;
    }
    memcpy(word, &wide, sizeof wide);
    return HUGE_INT;
}

static uint32_t load_float(PyObject *object, uint64_t *word) {
    double value = PyFloat_AsDouble(object);
    memcpy(word, &value, sizeof value);
    return FLOAT;
}

static bool is_text(PyObject *object) {
    return PyUnicode_Check(object) || PyBytes_Check(object) || PyByteArray_Check(object);
}

static const char *text_of(PyObject *object, Py_ssize_t *size) {
    if (PyUnicode_Check(object)) return PyUnicode_AsUTF8AndSize(object, size);
    if (PyBytes_Check(object)) {
        *size = PyBytes_Size(object);
        return PyBytes_AsString(object);
    }
    *size = PyByteArray_Size(object);
    return PyByteArray_AsString(object);
}

// The kind of an object. `word` gets a number's bits, or the length of a str or bytes for `bpy_copy`.
uint32_t bpy_load(uint64_t handle, uint64_t *word) {
    PyObject *object = usable(handle);
    if (!object) return FAILED;
    if (object == Py_None) return NONE;
    if (PyBool_Check(object)) {
        *word = object == Py_True;
        return BOOL;
    }
    if (PyLong_Check(object)) return load_int(object, word);
    if (PyFloat_Check(object)) return load_float(object, word);
    if (is_text(object)) {
        Py_ssize_t size;
        if (!text_of(object, &size)) {  // a str with a lone surrogate has no UTF-8
            keep_error();
            return FAILED;
        }
        *word = (uint64_t)size;
        return PyUnicode_Check(object) ? STR : BYTES;
    }
    // A number of another library, such as NumPy's.
    bool is_int = PyIndex_Check(object);
    if (!is_int && !PyType_GetSlot(Py_TYPE(object), Py_nb_float)) return OTHER;
    PyObject *number = is_int ? PyNumber_Index(object) : PyNumber_Float(object);
    if (!number) {
        keep_error();
        return FAILED;
    }
    uint32_t kind = is_int ? load_int(number, word) : load_float(number, word);
    Py_DECREF(number);
    return kind;
}

// Copy the str or bytes that `bpy_load` has just measured. Anything else leaves `out` as it was.
void bpy_copy(uint64_t handle, uint8_t *out, size_t size) {
    PyObject *object = usable(handle);
    if (!object || !is_text(object)) return;
    Py_ssize_t measured;
    const char *text = text_of(object, &measured);
    if ((size_t)measured == size) memcpy(out, text, size);
}

#define MAKE(name, parameters, object) \
    uint64_t name parameters { return may_use_python() ? own(object) : 0; }
MAKE(bpy_none, (void), Py_NewRef(Py_None))
MAKE(bpy_bool, (uint32_t value), PyBool_FromLong(value))
MAKE(bpy_int, (int64_t value), PyLong_FromLongLong(value))
MAKE(bpy_uint, (uint64_t value), PyLong_FromUnsignedLongLong(value))
MAKE(bpy_float, (double value), PyFloat_FromDouble(value))
MAKE(bpy_str, (const char *text, size_t size), PyUnicode_FromStringAndSize(text, (Py_ssize_t)size))
MAKE(bpy_bytes, (const char *data, size_t size), PyBytes_FromStringAndSize(data, (Py_ssize_t)size))

// Release an object, and all that this call was given after it.
void bpy_release(uint64_t handle) {
    if (!usable(handle)) return;
    top->generation = next_generation();
    size_t first = index_of(handle);
    while (top->used > first) Py_DECREF(top->references[--top->used].object);
}

// Whether something worked, with the error kept if not.
static uint32_t succeed(bool good) {
    if (!good) keep_error();
    return good;
}

// The containers, for convert.blood, which has the same numbers.
enum { SEQUENCE, TUPLE, SET, DICT };
enum { OPENED = 1, WRONG_TYPE };

// The items of a container, as a list or tuple of `count` that nobody changes. A dict's items are its pairs.
uint32_t bpy_items(uint64_t handle, uint32_t wanted, uint64_t *items, uint64_t *count) {
    PyObject *object = usable(handle);
    if (!object) return FAILED;
    PyObject *found = NULL;
    if (wanted == TUPLE) {
        if (!PyTuple_Check(object)) return WRONG_TYPE;
        found = Py_NewRef(object);
    } else if (wanted == DICT) {
        if (!PyDict_Check(object)) return WRONG_TYPE;
        found = PyDict_Items(object);
    } else {
        if (wanted == SET ? !PyAnySet_Check(object) : !PySequence_Check(object) || PyUnicode_Check(object)) {
            return WRONG_TYPE;
        }
        found = PySequence_List(object);
    }
    if (found) *count = (uint64_t)(wanted == TUPLE ? PyTuple_Size(found) : PyList_Size(found));
    *items = own(found);
    return *items ? OPENED : FAILED;
}

// One of the items that `bpy_items` found.
uint64_t bpy_item(uint64_t items, uint64_t index) {
    PyObject *object = usable(items);
    if (!object) return 0;
    Py_ssize_t i = (Py_ssize_t)index;
    return own(Py_XNewRef(PyTuple_Check(object) ? PyTuple_GetItem(object, i) : PyList_GetItem(object, i)));
}

MAKE(bpy_container, (uint32_t kind), kind == DICT ? PyDict_New() : kind == SET ? PySet_New(NULL) : PyList_New(0))

// Add an item to a list or set, or a key and its value to a dict.
uint32_t bpy_add(uint64_t container, uint64_t item, uint64_t value) {
    PyObject *object = usable(container), *added = object ? object_of(item) : NULL;
    if (!added) return false;
    if (PyDict_Check(object)) {
        PyObject *with = object_of(value);
        return with && succeed(PyDict_SetItem(object, added, with) == 0);
    }
    return succeed((PyList_Check(object) ? PyList_Append(object, added) : PySet_Add(object, added)) == 0);
}

// Make a list a tuple, in place.
uint32_t bpy_freeze(uint64_t handle) {
    PyObject *list = usable(handle);
    if (!list) return false;
    PyObject *tuple = PyList_AsTuple(list);
    if (!tuple) return succeed(false);
    top->references[index_of(handle)].object = tuple;
    Py_DECREF(list);
    return true;
}

uint32_t bpy_is_none(uint64_t handle) { return usable(handle) == Py_None; }

static PyObject *text_from(const char *text, size_t size) {
    return PyUnicode_FromStringAndSize(text, (Py_ssize_t)size);
}

uint64_t bpy_import(const char *name, size_t size) {
    if (!may_use_python()) return 0;
    PyObject *text = text_from(name, size);
    PyObject *module = text ? PyImport_Import(text) : NULL;
    Py_XDECREF(text);
    return own(module);
}

// The name of an attribute. Python's cache of attributes works by the identity of names, so they are interned.
static PyObject *name_from(const char *text, size_t size) {
    PyObject *name = text_from(text, size);
    if (name) PyUnicode_InternInPlace(&name);
    return name;
}

uint64_t bpy_attribute(uint64_t handle, const char *name, size_t size) {
    PyObject *object = usable(handle);
    if (!object) return 0;
    PyObject *text = name_from(name, size);
    PyObject *found = text ? PyObject_GetAttr(object, text) : NULL;
    Py_XDECREF(text);
    return own(found);
}

uint32_t bpy_set_attribute(uint64_t handle, const char *name, size_t size, uint64_t value) {
    PyObject *object = usable(handle), *set = object ? object_of(value) : NULL;
    if (!set) return false;
    PyObject *text = name_from(name, size);
    bool good = text && PyObject_SetAttr(object, text, set) == 0;
    Py_XDECREF(text);
    return succeed(good);
}

// `object[key]`
uint64_t bpy_at(uint64_t handle, uint64_t key) {
    PyObject *object = usable(handle), *found = object ? object_of(key) : NULL;
    return found ? own(PyObject_GetItem(object, found)) : 0;
}

uint32_t bpy_set_at(uint64_t handle, uint64_t key, uint64_t value) {
    PyObject *object = usable(handle), *found = object ? object_of(key) : NULL, *set = found ? object_of(value) : NULL;
    return set && succeed(PyObject_SetItem(object, found, set) == 0);
}

// Call an object with a tuple, and with a dict or 0.
uint64_t bpy_call(uint64_t callable, uint64_t arguments, uint64_t keywords) {
    PyObject *object = usable(callable), *tuple = object ? object_of(arguments) : NULL;
    PyObject *dict = tuple && keywords ? object_of(keywords) : NULL;
    if (!tuple || (keywords && !dict)) return 0;
    if (PyTuple_Check(tuple) && (!dict || PyDict_Check(dict))) return own(PyObject_Call(object, tuple, dict));
    PyErr_SetString(PyExc_TypeError, "Blood called an object without a tuple and a dict");
    return own(NULL);
}

// The next item of an iterator. Returns 1, 2 at the end, or 0 on failure.
uint32_t bpy_next(uint64_t iterator, uint64_t *item) {
    PyObject *object = usable(iterator);
    if (!object) return FAILED;
    PyObject *found = NULL;
    if (PyIter_Check(object)) {
        found = PyIter_Next(object);
        if (!found && !PyErr_Occurred()) return WRONG_TYPE;
    } else {
        PyErr_SetString(PyExc_TypeError, "Blood used an object as an iterator that isn't one");
    }
    *item = own(found);
    return *item ? OPENED : FAILED;
}

// Refuse a value: `why` is 0 for its type, 1 for its range, 2 for its value, and 3 for the type of something in it.
void bpy_refuse(uint64_t handle, uint32_t why, const char *text, size_t size) {
    PyObject *object = usable(handle);
    if (!object) return;
    PyObject *classes[] = {PyExc_TypeError, PyExc_OverflowError, PyExc_ValueError, PyExc_TypeError};
    size_t index = index_of(handle);
    PyObject *place = index < top->function->count
                          ? PyUnicode_FromFormat("argument '%U': ", top->function->parameters[index].name)
                          : PyUnicode_FromString("");
    PyObject *type = place ? PyType_GetName(Py_TYPE(object)) : NULL;
    PyObject *reason = type ? text_from(text, size) : NULL;
    if (reason && why == 0) {
        PyErr_Format(PyExc_TypeError, "%Uexpected %U, got %U", place, reason, type);
    } else if (reason) {
        PyErr_Format(classes[why & 3], "%U%U", place, reason);
    }
    Py_XDECREF(place);
    Py_XDECREF(type);
    Py_XDECREF(reason);
    keep_error();
}

// Fail the call with the exception class made for the operation's error number `index`.
void bpy_raise(uint64_t index, const char *text, size_t size) {
    if (!may_use_python()) return;
    PyObject *class = PyList_GetItem(top->function->errors, (Py_ssize_t)index);
    PyObject *message = class ? text_from(text, size) : NULL;
    if (message) PyErr_SetObject(class, message);
    Py_XDECREF(message);
    keep_error();
}

// Fail with an exception.
void bpy_throw(uint64_t handle) {
    PyObject *exception = usable(handle);
    if (!exception) return;
    if (PyExceptionInstance_Check(exception)) {
        PyErr_SetObject((PyObject *)Py_TYPE(exception), exception);
    } else {
        PyErr_SetString(PyExc_TypeError, "Blood raised an object that isn't an exception");
    }
    keep_error();
}

// The exception that was kept, which is then forgotten, or 0 if there is none.
uint64_t bpy_caught(void) {
    if (!may_use_python() || !top->error.type) return 0;
    Error error = top->error;
    top->error = (Error){0};
    PyErr_NormalizeException(&error.type, &error.value, &error.trace);
    if (error.trace) PyException_SetTraceback(error.value, error.trace);
    Py_DECREF(error.type);
    Py_XDECREF(error.trace);
    return own(error.value);
}

// Forget an exception that only says that something failed, unlike a KeyboardInterrupt or a MemoryError. Returns whether
// it was one.
uint32_t bpy_forget(void) {
    PyObject *type = may_use_python() ? top->error.type : NULL;
    if (!PyErr_GivenExceptionMatches(type, PyExc_Exception) || PyErr_GivenExceptionMatches(type, PyExc_MemoryError)) {
        return false;
    }
    keep_error();  // of which there is none
    return true;
}

// The objects that Blood keeps after a call, by number. It is never released, like any other global in C.
static PyObject *kept;

// Returns the object's number, or 0 on failure.
uint64_t bpy_keep(uint64_t handle) {
    PyObject *object = usable(handle);
    if (!object) return 0;
    uint64_t number = next_generation();
    PyObject *key = PyLong_FromUnsignedLongLong(number);
    bool good = key && PyDict_SetItem(kept, key, object) == 0;
    Py_XDECREF(key);
    return succeed(good) ? number : 0;
}

// An object that was kept, and is released if `last`.
uint64_t bpy_kept(uint64_t number, uint32_t last) {
    if (!may_use_python()) return 0;
    PyObject *key = PyLong_FromUnsignedLongLong(number);
    PyObject *object = key ? Py_XNewRef(PyDict_GetItemWithError(kept, key)) : NULL;
    if (key && !object) PyErr_SetString(PyExc_ReferenceError, "Blood used an object that it didn't keep");
    if (object && last) PyDict_DelItem(kept, key);  // can't fail, as the key is there
    Py_XDECREF(key);
    return own(object);
}

void bpy_detach(void) {
    if (may_use_python()) top->released = PyEval_SaveThread();
}

static void attach(Frame *frame) {
    if (!frame->released) return;
    PyEval_RestoreThread(frame->released);
    frame->released = NULL;
}

void bpy_attach(void) { attach(top); }

static void enter(Frame *frame, const Function *function) {
    *frame = (Frame){
        .outer = top, .function = function, .generation = next_generation(), .room = INLINE_REFERENCES
    };
    frame->references = frame->inline_references;
    top = frame;
}

static PyObject *run(Frame *frame) {
    uint64_t result = brongersmai_dispatch(frame->function->operation, frame->generation << INDEX_BITS);
    int32_t trapped = blood_last_trap_code();
    attach(frame);  // a trap skips the operation's own
    PyObject *object = result && !frame->misused ? Py_XNewRef(object_of(result)) : NULL;
    if (trapped) {
        PyErr_Format(frame->function->trap, "%s", blood_last_trap_msg());
    } else if (frame->misused) {
        PyErr_SetString(PyExc_RuntimeError, "Blood used Python while the GIL was released");
    } else if (!object && frame->error.type) {
        PyErr_Restore(frame->error.type, frame->error.value, frame->error.trace);
        frame->error = (Error){0};
    } else if (!object) {
        PyErr_SetString(PyExc_SystemError, "Blood returned neither a value nor an error");
    }
    return object;
}

// Last, as releasing an object can run Python code, which can call Blood again.
static void leave(Frame *frame) {
    top = frame->outer;
    for (size_t i = 0; i < frame->used; i++) Py_XDECREF(frame->references[i].object);
    if (frame->references != frame->inline_references) PyMem_Free(frame->references);
    Py_XDECREF(frame->error.type);
    Py_XDECREF(frame->error.value);
    Py_XDECREF(frame->error.trace);
}

static void set_argument(Frame *frame, size_t index, PyObject *object) {
    frame->references[index] = (Reference){object, frame->generation};
}

// Make the tuple and the dict of the parameters that take all other arguments.
static bool bind_rest(Frame *frame, PyObject *const *arguments, size_t given) {
    const Function *function = frame->function;
    if (function->rest != NOWHERE) {
        size_t placed = given < function->positional ? given : function->positional;
        PyObject *rest = PyTuple_New((Py_ssize_t)(given - placed));
        if (!rest) return false;
        for (size_t i = placed; i < given; i++) {
            PyTuple_SetItem(rest, (Py_ssize_t)(i - placed), Py_NewRef(arguments[i]));
        }
        set_argument(frame, function->rest, rest);
    }
    if (function->named == NOWHERE) return true;
    PyObject *named = PyDict_New();
    set_argument(frame, function->named, named);
    return named;
}

static bool bind_keyword(Frame *frame, PyObject *keyword, PyObject *value) {
    const Function *function = frame->function;
    const char *name = function->method.ml_name;
    for (size_t i = function->only_positional; i < function->count; i++) {
        if (i == function->rest || i == function->named) continue;
        if (PyUnicode_Compare(keyword, function->parameters[i].name) != 0) continue;
        if (frame->references[i].object) {
            PyErr_Format(PyExc_TypeError, "%s() got multiple values for argument '%U'", name, keyword);
            return false;
        }
        set_argument(frame, i, Py_NewRef(value));
        return true;
    }
    if (function->named != NOWHERE) {
        return PyDict_SetItem(frame->references[function->named].object, keyword, value) == 0;
    }
    PyErr_Format(PyExc_TypeError, "%s() got an unexpected keyword argument '%U'", name, keyword);
    return false;
}

// Put the arguments in the frame's first references, as Python does for its own functions.
static bool bind(Frame *frame, PyObject *const *arguments, size_t given, PyObject *keywords) {
    const Function *function = frame->function;
    const char *name = function->method.ml_name;
    if (given > function->positional && function->rest == NOWHERE) {
        PyErr_Format(
            PyExc_TypeError, "%s() takes at most %zu positional arguments (%zu given)", name, function->positional, given
        );
        return false;
    }
    if (function->count > frame->room && !grow(frame, function->count)) return false;
    frame->used = function->count;
    if (!bind_rest(frame, arguments, given)) return false;
    for (size_t i = 0; i < given && i < function->positional; i++) set_argument(frame, i, Py_NewRef(arguments[i]));
    Py_ssize_t named = keywords ? PyTuple_Size(keywords) : 0;
    for (Py_ssize_t k = 0; k < named; k++) {
        if (!bind_keyword(frame, PyTuple_GetItem(keywords, k), arguments[given + (size_t)k])) return false;
    }
    for (size_t i = 0; i < function->count; i++) {
        if (frame->references[i].object) continue;
        if (!function->parameters[i].fallback) {
            PyErr_Format(PyExc_TypeError, "%s() missing required argument '%U'", name, function->parameters[i].name);
            return false;
        }
        set_argument(frame, i, Py_NewRef(function->parameters[i].fallback));
    }
    return true;
}

static PyObject *call(PyObject *self, PyObject *const *arguments, Py_ssize_t given, PyObject *keywords) {
    Frame frame;
    enter(&frame, PyModule_GetState(self));
    PyObject *result = bind(&frame, arguments, (size_t)given, keywords) ? run(&frame) : NULL;
    leave(&frame);
    return result;
}

static void free_function(void *self) {
    Function *function = PyModule_GetState(self);
    for (size_t i = 0; i < function->count; i++) {
        Py_DECREF(function->parameters[i].name);
        Py_XDECREF(function->parameters[i].fallback);
    }
    PyMem_Free(function->parameters);
    Py_XDECREF(function->errors);
    Py_XDECREF(function->trap);
    Py_XDECREF(function->spec);
}

static PyModuleDef function_module = {
    PyModuleDef_HEAD_INIT, .m_name = "function", .m_size = sizeof(Function), .m_free = free_function
};

static PyObject *attribute(const char *module, const char *name) {
    PyObject *imported = PyImport_ImportModule(module);
    PyObject *found = imported ? PyObject_GetAttrString(imported, name) : NULL;
    Py_XDECREF(imported);
    return found;
}

// The spec that the derive writes is a list of strings, each ending in a zero byte: see module.blood.
static const char *next(const char **spec) {
    const char *text = *spec;
    *spec += strlen(text) + 1;
    return text;
}

static bool add_parameter(Function *function, const char *name, const char *fallback) {
    Parameter *parameters = PyMem_Realloc(function->parameters, (function->count + 1) * sizeof *parameters);
    if (!parameters) {
        PyErr_NoMemory();
        return false;
    }
    function->parameters = parameters;
    Parameter parameter = {.name = PyUnicode_InternFromString(name)};
    if (!parameter.name) return false;
    parameters[function->count++] = parameter;
    if (!*fallback) return true;
    PyObject *evaluate = attribute("ast", "literal_eval");
    PyObject *value = evaluate ? PyObject_CallFunction(evaluate, "s", fallback) : NULL;
    parameters[function->count - 1].fallback = value;
    Py_XDECREF(evaluate);
    return value != NULL;
}

// Everything the module's parts share while it is being filled.
typedef struct {
    PyObject *module, *package, *name, *errors, *trap, *spec;
} Building;

static bool add_function(const Building *building, uint64_t operation, const char **spec) {
    PyObject *self = PyModule_Create(&function_module);
    if (!self) return false;
    Function *function = PyModule_GetState(self);
    function->operation = operation;
    function->errors = Py_NewRef(building->errors);
    function->trap = Py_NewRef(building->trap);
    function->spec = Py_NewRef(building->spec);
    const char *name = next(spec);
    function->method = (PyMethodDef){
        name, (PyCFunction)(void (*)(void))call, METH_FASTCALL | METH_KEYWORDS, next(spec)
    };
    function->rest = function->named = NOWHERE;
    bool good = true;
    size_t only_keyword = NOWHERE;
    for (const char *parameter; good && *(parameter = next(spec));) {
        if (strcmp(parameter, "/") == 0) {
            function->only_positional = function->count;
        } else if (strcmp(parameter, "*") == 0) {
            only_keyword = function->count;
        } else {
            size_t stars = strspn(parameter, "*");
            if (stars == 1) function->rest = function->count;
            if (stars == 2) function->named = function->count;
            if (stars && only_keyword == NOWHERE) only_keyword = function->count;
            good = add_parameter(function, parameter + stars, next(spec));
        }
    }
    function->positional = only_keyword < function->count ? only_keyword : function->count;
    PyObject *made = good ? PyCFunction_NewEx(&function->method, self, building->name) : NULL;
    good = made && PyModule_AddObjectRef(building->module, name, made) == 0;
    Py_XDECREF(made);
    Py_DECREF(self);
    return good;
}

static PyObject *add_exception(const Building *building, const char *name, PyObject *base, const char *doc) {
    PyObject *full = PyUnicode_FromFormat("%S.%s", building->name, name);
    const char *text = full ? PyUnicode_AsUTF8AndSize(full, NULL) : NULL;
    PyObject *made = text ? PyErr_NewExceptionWithDoc(text, *doc ? doc : NULL, base, NULL) : NULL;
    if (made && PyModule_AddObjectRef(building->module, name, made) < 0) {
        Py_DECREF(made);
        made = NULL;
    }
    Py_XDECREF(full);
    return made;
}

static bool add_error(const Building *building, const char **spec) {
    const char *name = next(spec);
    PyObject *base = attribute("builtins", next(spec));
    PyObject *made = base ? add_exception(building, name, base, next(spec)) : NULL;
    bool good = made && PyList_Append(building->errors, made) == 0;
    Py_XDECREF(made);
    Py_XDECREF(base);
    return good;
}

// Start a module. The first is the extension itself, without a name. A submodule also goes in `sys.modules`, so
// that `import package.submodule` works.
static bool start_module(Building *building, PyObject *extension, const char **spec) {
    const char *name = next(spec), *doc = next(spec);
    Py_CLEAR(building->errors);
    building->module = extension;
    if (*name) {
        PyObject *full = PyUnicode_FromFormat("%S.%s", building->package, name);
        PyObject *submodule = full ? PyImport_AddModuleObject(full) : NULL;
        Py_XDECREF(building->name);
        building->name = full;
        building->module = submodule;  // borrowed: `sys.modules` holds it
        if (!submodule || PyModule_AddObjectRef(extension, name, submodule) < 0) return false;
    }
    building->errors = PyModule_SetDocString(building->module, doc) == 0 ? PyList_New(0) : NULL;
    return building->errors;
}

static bool fill(Building *building, PyObject *extension) {
    building->module = extension;
    building->package = PyObject_GetAttrString(extension, "__name__");
    if (!building->package) return false;
    building->name = Py_NewRef(building->package);
    building->trap = add_exception(building, "BloodTrap", PyExc_BaseException, "A crash in Blood code.");
    if (!building->trap) return false;
    Function whole = {.operation = (uint64_t)SPEC_OPERATION, .trap = building->trap};
    Frame frame;
    enter(&frame, &whole);
    building->spec = run(&frame);
    leave(&frame);
    if (!building->spec) return false;
    const char *spec = PyBytes_AsString(building->spec);
    uint64_t module = 0, function = 0;
    bool good = true;
    while (good && *spec) {
        const char *kind = next(&spec);
        if (strcmp(kind, "module") == 0) {
            good = start_module(building, extension, &spec);
            module++;
            function = 0;
        } else if (strcmp(kind, "error") == 0) {
            good = add_error(building, &spec);
        } else {
            good = add_function(building, (module - 1) << 32 | function++, &spec);
        }
    }
    return good;
}

static int execute(PyObject *extension) {
    Building building = {0};
    if (!kept) kept = PyDict_New();
    bool good = kept && fill(&building, extension);
    Py_XDECREF(building.package);
    Py_XDECREF(building.name);
    Py_XDECREF(building.errors);
    Py_XDECREF(building.trap);
    Py_XDECREF(building.spec);
    return good ? 0 : -1;
}

static PyModuleDef_Slot slots[] = {{Py_mod_exec, execute}, {0}};
static PyModuleDef extension_module = {
    PyModuleDef_HEAD_INIT, .m_name = "extension", .m_size = 0, .m_slots = slots
};

#pragma GCC visibility pop

// BRONGERSMAI_INIT is `PyInit_` and the module's name, defined by the build.
PyMODINIT_FUNC BRONGERSMAI_INIT(void) { return PyModuleDef_Init(&extension_module); }
