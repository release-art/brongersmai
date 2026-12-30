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
#include <stdlib.h>
#include <string.h>
#include <structmember.h>
#include "async.h"  // `async_source`, made by the build from `_async.py`

// Made by the build: the entry point for the whole extension, another for calls that can be cancelled, and Blood's runtime
// hooks.
extern uint64_t brongersmai_dispatch(uint64_t operation, uint64_t arguments);
extern uint64_t brongersmai_dispatch_async(uint64_t operation, uint64_t arguments);
extern int32_t blood_last_trap_code(void);
extern const char *blood_last_trap_msg(void);

// Only the module's init function is visible outside the extension.
#pragma GCC visibility push(hidden)

typedef struct {
    PyObject *name;      // interned
    PyObject *fallback;  // NULL when the argument is required
} Parameter;

// A Blood type whose values Python sees as instances. Python's own `type` makes the class, as it does for a `class`
// statement, and gives each instance a slot that holds a Value. The state lives in a module object, the holder.
// ponytail: a class is never freed, as it and its methods refer to each other. That matters only to a program that
// imports an extension again and again.
typedef struct {
    uint64_t unit;       // of its operations
    uint64_t table;      // where Blood has the values
    PyObject *type;      // the class
    PyObject *slot;      // the descriptor of the instances' slot, or at first its name
    PyObject *variants;  // of an enum: its constants, or a subclass for each if any has fields
    newfunc allocate;    // the one of the built-in type that it derives from
    const char *path;    // the full name of its Blood type
    size_t path_size;
    PyObject *spec;  // the bytes that hold `path`
} Class;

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
    PyObject *classes;  // the holder of each class, by the full name of its Blood type
    PyObject *holder;   // of the class that it belongs to, or NULL
    Class *class;
    bool operator;  // it returns NotImplemented for an argument of the wrong type
    bool asynchronous, streams;  // it is a coroutine function, or an asynchronous generator
    size_t input;                // the parameter that takes an asynchronous iterable, or NOWHERE
} Function;

typedef struct {
    PyObject *type, *value, *trace;
} Error;

enum { INLINE_REFERENCES = 16, INDEX_BITS = 24, UNIT_BITS = 32, SPEC_OPERATION = -1 };
// Operations on a class's table, which class.blood has too. They take and return plain numbers.
enum { MAKE_TABLE = 0xffffffff, DROP = 0xfffffffe, ADOPT = 0xfffffffd, DISCARD = 0xfffffffc };
#define NOWHERE SIZE_MAX
// Operations on an asynchronous call, and on its pipes, which async.blood has too.
enum { CONTROL = 0xfffffffe, CANCEL = 0, FORGET = 1 };
enum { OPEN = 1, CLOSE, DROP_PIPE, HAS_ROOM, PASS, PART_BITS = 16 };
enum { IN, OUT, PIPES };

// A handle is a reference's generation and its index in the frame. What takes the place of a released reference is of
// a later generation, so an old handle never finds it.
typedef struct {
    PyObject *object;
    uint64_t generation;
} Reference;

// A call of an asynchronous function, from when Python makes it until all of it has ended: see `_async.py`.
typedef struct {
    PyObject_HEAD
    PyObject *self;         // the function's
    PyObject *arguments;    // a tuple with one for each parameter
    uint64_t source;        // what cancels it in Blood, while it runs, or 0
    uint64_t pipes[PIPES];  // in Blood, or 0
    bool begun, cancelled;
} Job;

// One call into Blood.
typedef struct Frame {
    struct Frame *outer;
    const Function *function;
    Job *job;                 // or NULL
    PyThreadState *released;  // set while the GIL is released
    bool misused;             // Python was used while the GIL was released
    bool refused;             // the error is that an argument doesn't fit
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
    top->refused = false;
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
    PyObject *errors[] = {
        PyExc_TypeError, PyExc_OverflowError, PyExc_ValueError, PyExc_TypeError, PyExc_RuntimeError
    };
    why %= sizeof errors / sizeof *errors;
    size_t index = index_of(handle);
    PyObject *place = index < top->function->count
                          ? PyUnicode_FromFormat("argument '%U': ", top->function->parameters[index].name)
                          : PyUnicode_FromString("");
    PyObject *type = place ? PyType_GetName(Py_TYPE(object)) : NULL;
    PyObject *reason = type ? text_from(text, size) : NULL;
    if (reason && why == 0) {
        PyErr_Format(PyExc_TypeError, "%Uexpected %U, got %U", place, reason, type);
    } else if (reason) {
        PyErr_Format(errors[why], "%U%U", place, reason);
    }
    Py_XDECREF(place);
    Py_XDECREF(type);
    Py_XDECREF(reason);
    keep_error();
    // Neither a value in use nor a lack of memory says that an operator can't take this argument.
    top->refused = index < top->function->count && why != 4 && top->error.type == errors[why];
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

// The types of the bridge's own objects, made at the first import and never released, like any other global in C.
enum { CELL, VALUE, METHOD, JOB, TYPES };
static PyObject *types[TYPES], *bound_method;

// An object that Blood keeps after a call. A cell is loose until an instance holds it: then it goes with the instance,
// and Python's garbage collector sees it.
typedef struct {
    PyObject_HEAD
    PyObject *number, *object;
    bool loose;
} Cell;

// Where each cell is, by its number.
static PyObject *kept;

// Show an object's type, and what it holds or NULL, to the garbage collector.
static int visit_both(PyObject *self, PyObject *held, visitproc visit, void *arg) {
    int stop = visit((PyObject *)Py_TYPE(self), arg);
    return stop || !held ? stop : visit(held, arg);
}

static int visit_cell(PyObject *self, visitproc visit, void *arg) {
    return visit_both(self, ((Cell *)self)->object, visit, arg);
}

static void free_cell(PyObject *self) {
    Cell *cell = (Cell *)self;
    PyTypeObject *type = Py_TYPE(self);
    PyObject_GC_UnTrack(self);
    Error error;
    PyErr_Fetch(&error.type, &error.value, &error.trace);
    if (cell->number && PyDict_DelItem(kept, cell->number) < 0) PyErr_Clear();  // `bpy_keep` failed before it was there
    PyErr_Restore(error.type, error.value, error.trace);
    Py_XDECREF(cell->number);
    Py_XDECREF(cell->object);
    PyObject_GC_Del(self);
    Py_DECREF(type);
}

// Returns the object's number, or 0 on failure. With `briefly`, it is released at the end of the call unless an
// instance holds it by then.
uint64_t bpy_keep(uint64_t handle, uint32_t briefly) {
    PyObject *object = usable(handle);
    if (!object) return 0;
    Cell *cell = PyObject_GC_New(Cell, (PyTypeObject *)types[CELL]);
    if (!cell) return succeed(false);
    uint64_t number = next_generation();
    cell->number = PyLong_FromUnsignedLongLong(number);
    cell->object = Py_NewRef(object);
    cell->loose = !briefly;
    PyObject_GC_Track(cell);
    PyObject *place = cell->number ? PyLong_FromVoidPtr(cell) : NULL;
    bool good = place && PyDict_SetItem(kept, cell->number, place) == 0;
    Py_XDECREF(place);
    if (!good) Py_DECREF(cell);
    return succeed(good) && (!briefly || own((PyObject *)cell)) ? number : 0;
}

// The cell of that number, borrowed, or NULL with an exception.
static Cell *cell_of(uint64_t number) {
    PyObject *key = PyLong_FromUnsignedLongLong(number);
    PyObject *place = key ? PyDict_GetItemWithError(kept, key) : NULL;
    if (key && !place) PyErr_SetString(PyExc_ReferenceError, "Blood used an object that it didn't keep");
    Py_XDECREF(key);
    return place ? PyLong_AsVoidPtr(place) : NULL;
}

static void let_go(Cell *cell) {
    if (!cell->loose) return;
    cell->loose = false;
    Py_DECREF(cell);
}

// An object that was kept, and is released if `last`. Then only an instance can still hold it.
uint64_t bpy_kept(uint64_t number, uint32_t last) {
    if (!may_use_python()) return 0;
    Cell *cell = cell_of(number);
    if (!cell) return own(NULL);
    PyObject *object = Py_NewRef(cell->object);
    if (last) let_go(cell);
    return own(object);
}

// What an instance has in its slot: where its value is in Blood, and the objects that the value holds.
typedef struct {
    PyObject_HEAD
    PyObject *holder;  // of its class
    uint64_t key;      // in the class's table, or 0
    PyObject *held;    // a list of cells, or NULL
} Value;

static int visit_value(PyObject *self, visitproc visit, void *arg) {
    return visit_both(self, ((Value *)self)->held, visit, arg);
}

static uint64_t current_table;  // guarded by the GIL

uint64_t bpy_current_table(void) { return current_table; }

// Run an operation on a class's table. This needs no frame, as an instance can be dropped outside a call.
static uint64_t use_table(const Class *class, uint64_t operation, uint64_t word) {
    current_table = class->table;
    return brongersmai_dispatch(class->unit << UNIT_BITS | operation, word);
}

static void free_value(PyObject *self) {
    Value *value = (Value *)self;
    PyTypeObject *type = Py_TYPE(self);
    PyObject_GC_UnTrack(self);
    use_table(PyModule_GetState(value->holder), DROP, value->key);
    Py_XDECREF(value->held);
    Py_DECREF(value->holder);
    PyObject_GC_Del(self);
    Py_DECREF(type);
}

// The holder of a class, by the full name of its Blood type, or NULL with the error kept.
static PyObject *holder_of(const char *path, size_t size) {
    if (!may_use_python()) return NULL;
    const Class *own = top->function->class;
    if (own && own->path_size == size && !memcmp(own->path, path, size)) return top->function->holder;
    PyObject *name = text_from(path, size);
    PyObject *holder = name ? PyDict_GetItemWithError(top->function->classes, name) : NULL;
    if (name && !holder) {
        PyErr_Format(PyExc_RuntimeError, "%R isn't in the extension: add it to `classes` in setup.py", name);
    }
    Py_XDECREF(name);
    if (!holder) keep_error();
    return holder;
}

static Class *class_of(const char *path, size_t size) {
    PyObject *holder = holder_of(path, size);
    return holder ? PyModule_GetState(holder) : NULL;
}

// The class's table in Blood, or 0 on failure.
uint64_t bpy_table(const char *path, size_t size) {
    Class *class = class_of(path, size);
    return class ? class->table : 0;
}

static PyObject *allocate(const Class *class, PyObject *type) {
    PyObject *nothing = PyTuple_New(0);  // which Python always has
    PyObject *object = class->allocate((PyTypeObject *)type, nothing, NULL);
    Py_DECREF(nothing);
    return object;
}

// A new instance, without a value. An enum's is of the subclass for the variant.
uint64_t bpy_instance(const char *path, size_t size, uint64_t variant) {
    Class *class = class_of(path, size);
    if (!class) return 0;
    bool plain = PyList_Size(class->variants) == 0;
    return own(allocate(class, plain ? class->type : PyList_GetItem(class->variants, (Py_ssize_t)variant)));
}

// The constant of an enum whose variants have no fields.
uint64_t bpy_constant(const char *path, size_t size, uint64_t variant) {
    Class *class = class_of(path, size);
    return class ? own(Py_XNewRef(PyList_GetItem(class->variants, (Py_ssize_t)variant))) : 0;
}

// What is in an instance's slot, borrowed, or NULL with the error kept.
static Value *slot_of(const Class *class, PyObject *object) {
    descrgetfunc get = (descrgetfunc)PyType_GetSlot(Py_TYPE(class->slot), Py_tp_descr_get);
    PyObject *value = get(class->slot, object, NULL);
    if (value) {
        Py_DECREF(value);
        return (Value *)value;
    }
    PyObject *name = PyType_GetName((PyTypeObject *)class->type);
    PyErr_Format(PyExc_TypeError, "the constructor of a class based on %R must return a value for that class too", name);
    Py_DECREF(name);
    keep_error();
    return NULL;
}

// Where an instance's value is. Returns 1, 2 if it is no instance, or 0 on failure.
uint32_t bpy_value(uint64_t handle, const char *path, size_t size, uint64_t *table, uint64_t *key) {
    Class *class = class_of(path, size);
    PyObject *object = class ? object_of(handle) : NULL;
    if (!object) return FAILED;
    if (!PyObject_TypeCheck(object, (PyTypeObject *)class->type)) return WRONG_TYPE;
    Value *value = slot_of(class, object);
    if (!value) return FAILED;
    *table = class->table;
    *key = value->key;
    return OPENED;
}

// Give an instance its value, which is dropped with it, or on failure.
uint32_t bpy_give(uint64_t handle, const char *path, size_t size, uint64_t key) {
    PyObject *holder = holder_of(path, size), *object = holder ? object_of(handle) : NULL;
    if (!object) return false;
    Value *value = PyObject_GC_New(Value, (PyTypeObject *)types[VALUE]);
    if (!value) {
        use_table(PyModule_GetState(holder), DROP, key);
        return succeed(false);
    }
    value->holder = Py_NewRef(holder);
    value->key = key;
    value->held = NULL;
    PyObject_GC_Track(value);
    PyObject *slot = ((Class *)PyModule_GetState(holder))->slot;
    descrsetfunc set = (descrsetfunc)PyType_GetSlot(Py_TYPE(slot), Py_tp_descr_set);
    bool good = set(slot, object, (PyObject *)value) == 0;
    Py_DECREF(value);
    return succeed(good);
}

uint32_t bpy_adopt(uint64_t handle, const char *path, size_t size, uint64_t boxed) {
    Class *class = class_of(path, size);
    return class && bpy_give(handle, path, size, use_table(class, ADOPT, boxed));
}

// Drop a value in a box, if it is still there.
void bpy_discard(const char *path, size_t size, uint64_t boxed) {
    Class *class = class_of(path, size);
    if (class) use_table(class, DISCARD, boxed);
}

// Make an instance hold exactly these of the kept objects.
uint32_t bpy_hold(uint64_t handle, const char *path, size_t size, const uint64_t *numbers, size_t count) {
    Class *class = class_of(path, size);
    PyObject *object = class ? object_of(handle) : NULL;
    if (!object) return false;
    Value *value = slot_of(class, object);
    if (!value) return false;
    if (!count && !value->held) return true;
    PyObject *cells = PyList_New(0);
    bool good = cells;
    for (size_t i = 0; good && i < count; i++) {
        Cell *cell = cell_of(numbers[i]);
        good = cell && PyList_Append(cells, (PyObject *)cell) == 0;
        if (good) let_go(cell);
    }
    if (good) {
        PyObject *old = value->held;
        value->held = cells;
        cells = old;
    }
    Py_XDECREF(cells);
    return succeed(good);
}

// End an iteration, or an asynchronous one.
void bpy_stop(uint32_t asynchronous) {
    if (!may_use_python()) return;
    PyErr_SetNone(asynchronous ? PyExc_StopAsyncIteration : PyExc_StopIteration);
    keep_error();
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

void bpy_begin(uint64_t source) {
    if (top->job) top->job->source = source;
}

uint64_t bpy_pipe(uint32_t which) { return top->job ? top->job->pipes[which % PIPES] : 0; }

static void enter(Frame *frame, const Function *function) {
    *frame = (Frame){
        .outer = top, .function = function, .generation = next_generation(), .room = INLINE_REFERENCES
    };
    frame->references = frame->inline_references;
    top = frame;
}

// Run the frame's function, or an operation on one of its pipes, with the reference at `index`.
static PyObject *run_part(Frame *frame, uint64_t part, size_t index) {
    uint64_t operation = frame->function->operation + (part << PART_BITS);
    uint64_t arguments = frame->generation << INDEX_BITS | index;
    bool cancellable = frame->job && !part;
    uint64_t result = (cancellable ? brongersmai_dispatch_async : brongersmai_dispatch)(operation, arguments);
    int32_t trapped = blood_last_trap_code();
    attach(frame);  // a trap skips the operation's own
    PyObject *object = result && !frame->misused ? Py_XNewRef(object_of(result)) : NULL;
    if (trapped) {
        PyErr_Format(frame->function->trap, "%s", blood_last_trap_msg());
    } else if (frame->misused) {
        PyErr_SetString(PyExc_RuntimeError, "Blood used Python while the GIL was released");
    } else if (!object && frame->refused && frame->function->operator) {
        object = Py_NewRef(Py_NotImplemented);
    } else if (!object && frame->error.type) {
        PyErr_Restore(frame->error.type, frame->error.value, frame->error.trace);
        frame->error = (Error){0};
    } else if (!object) {
        PyErr_SetString(PyExc_SystemError, "Blood returned neither a value nor an error");
    }
    return object;
}

static PyObject *run(Frame *frame) { return run_part(frame, 0, 0); }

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
    if (function->count + 2 > frame->room && !grow(frame, function->count + 2)) return false;  // two more for `construct`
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

// The number that an operation on a pipe has after the function's own.
static uint64_t part_of(size_t which, uint64_t operation) { return operation + which * PASS; }

// These operations need no frame, as they don't use Python.
static uint64_t use_pipe(const Job *job, size_t which, uint64_t operation) {
    const Function *function = PyModule_GetState(job->self);
    uint64_t part = part_of(which, operation) << PART_BITS;
    return brongersmai_dispatch(function->operation + part, job->pipes[which]);
}

static void control(const Job *job, uint64_t operation) {
    if (job->source) brongersmai_dispatch((uint64_t)CONTROL << UNIT_BITS | operation, job->source);
}

static int visit_job(PyObject *self, visitproc visit, void *arg) {
    return visit_both(self, ((Job *)self)->arguments, visit, arg);
}

static void free_job(PyObject *self) {
    Job *job = (Job *)self;
    PyTypeObject *type = Py_TYPE(self);
    PyObject_GC_UnTrack(self);
    for (size_t i = 0; i < PIPES; i++) {
        if (job->pipes[i]) use_pipe(job, i, DROP_PIPE);
    }
    Py_DECREF(job->self);
    Py_DECREF(job->arguments);
    PyObject_GC_Del(self);
    Py_DECREF(type);
}

// Keep a call and its arguments for later.
static Job *new_job(PyObject *self, const Frame *frame) {
    const Function *function = frame->function;
    PyObject *arguments = PyTuple_New((Py_ssize_t)function->count);
    Job *job = arguments ? PyObject_GC_New(Job, (PyTypeObject *)types[JOB]) : NULL;
    if (!job) {
        Py_XDECREF(arguments);
        return NULL;
    }
    for (size_t i = 0; i < function->count; i++) {
        PyTuple_SetItem(arguments, (Py_ssize_t)i, Py_NewRef(frame->references[i].object));
    }
    job->self = Py_NewRef(self);
    job->arguments = arguments;
    job->source = job->pipes[IN] = job->pipes[OUT] = 0;
    job->begun = job->cancelled = false;
    PyObject_GC_Track(job);
    bool wanted[PIPES] = {[IN] = function->input != NOWHERE, [OUT] = function->streams};
    for (size_t i = 0; i < PIPES; i++) {
        if (!wanted[i]) continue;
        job->pipes[i] = use_pipe(job, i, OPEN);
        if (job->pipes[i]) continue;
        PyErr_SetString(PyExc_RuntimeError, "too many values are shared with Python at once");
        Py_DECREF(job);
        return NULL;
    }
    return job;
}

// In a traceback, and for the tests' measure of coverage.
#ifndef BRONGERSMAI_ASYNC_FILE
#define BRONGERSMAI_ASYNC_FILE "<brongersmai>"
#endif

// The `Driver` of `_async.py`, made for the first asynchronous call, so that others needn't wait for asyncio. It is never
// released, like any other global in C.
static PyObject *driver;

static bool make_driver(void) {
    // Blood code that imports something does so for the Python code that called it, which needs these.
    PyObject *globals = Py_BuildValue("{sO}", "__builtins__", PyEval_GetBuiltins());
    PyObject *code = globals ? Py_CompileString(async_source, BRONGERSMAI_ASYNC_FILE, Py_file_input) : NULL;
    PyObject *ran = code ? PyEval_EvalCode(code, globals, globals) : NULL;
    if (ran) driver = PyObject_CallFunction(PyDict_GetItemString(globals, "Driver"), "i", BRONGERSMAI_ASYNC_THREADS);
    Py_XDECREF(ran);
    Py_XDECREF(code);
    Py_XDECREF(globals);
    return driver;
}

// Make the coroutine or asynchronous generator that runs the call.
static PyObject *start(PyObject *self, const Frame *frame) {
    const Function *function = frame->function;
    Job *job = driver || make_driver() ? new_job(self, frame) : NULL;
    if (!job) return NULL;
    PyObject *streams = function->streams ? Py_True : Py_False;
    PyObject *input = function->input != NOWHERE ? frame->references[function->input].object : NULL;
    const char *format = input ? "OsOO" : "OsO";
    PyObject *made = PyObject_CallFunction(driver, format, job, function->method.ml_name, streams, input);
    Py_DECREF(job);
    return made;
}

static PyObject *run_job(PyObject *self, PyObject *Py_UNUSED(none)) {
    Job *job = (Job *)self;
    PyObject *result = NULL;
    if (job->cancelled) {
        result = Py_NewRef(Py_None);
    } else {
        job->begun = true;
        Frame frame;
        enter(&frame, PyModule_GetState(job->self));
        frame.job = job;
        size_t count = frame.function->count;
        if (count <= frame.room || grow(&frame, count)) {
            frame.used = count;
            for (size_t i = 0; i < count; i++) {
                set_argument(&frame, i, Py_NewRef(PyTuple_GetItem(job->arguments, (Py_ssize_t)i)));
            }
            result = run(&frame);
        }
        leave(&frame);
        control(job, FORGET);
        job->source = 0;
    }
    // Whoever waits for this function must not do so for ever, also if it crashed.
    for (size_t i = 0; i < PIPES; i++) {
        if (job->pipes[i]) use_pipe(job, i, CLOSE);
    }
    return result;
}

static PyObject *cancel_job(PyObject *self, PyObject *Py_UNUSED(none)) {
    Job *job = (Job *)self;
    job->cancelled = true;
    control(job, CANCEL);
    if (job->pipes[OUT]) use_pipe(job, OUT, CLOSE);
    return PyBool_FromLong(job->begun);
}

// Pass values through a pipe. A value for Blood is where its parameter is, so that an error can name that.
static PyObject *pass(PyObject *self, size_t which, PyObject *value) {
    Job *job = (Job *)self;
    Frame frame;
    enter(&frame, PyModule_GetState(job->self));
    frame.job = job;
    size_t index = which == IN ? frame.function->input : 0;
    PyObject *result = NULL;
    if (index < frame.room || grow(&frame, index + 1)) {
        frame.used = index + 1;
        set_argument(&frame, index, Py_XNewRef(value));
        result = run_part(&frame, part_of(which, PASS), index);
    }
    leave(&frame);
    return result;
}

static PyObject *pull(PyObject *self, PyObject *Py_UNUSED(none)) { return pass(self, OUT, NULL); }

static PyObject *feed(PyObject *self, PyObject *value) { return pass(self, IN, value); }

static PyObject *has_room(PyObject *self, PyObject *Py_UNUSED(none)) {
    return PyBool_FromLong((long)use_pipe((Job *)self, IN, HAS_ROOM));
}

static PyObject *finish(PyObject *self, PyObject *Py_UNUSED(none)) {
    use_pipe((Job *)self, IN, CLOSE);
    Py_RETURN_NONE;
}

static PyObject *call(PyObject *self, PyObject *const *arguments, Py_ssize_t given, PyObject *keywords) {
    const Function *function = PyModule_GetState(self);
    PyObject *result = NULL;
    Frame frame;
    enter(&frame, function);
    if (bind(&frame, arguments, (size_t)given, keywords)) {
        result = function->asynchronous ? start(self, &frame) : run(&frame);
    }
    leave(&frame);
    return result;
}

// `__new__`: make an instance, which Blood finds after the arguments and gives its value. Its class comes next.
static PyObject *construct(PyObject *self, PyObject *const *arguments, Py_ssize_t given, PyObject *keywords) {
    const Function *function = PyModule_GetState(self);
    PyObject *type = given ? arguments[0] : Py_None, *class = function->class->type;
    if (!PyType_Check(type) || !PyType_IsSubtype((PyTypeObject *)type, (PyTypeObject *)class)) {
        PyErr_Format(PyExc_TypeError, "__new__() needs %R or a subclass first", class);
        return NULL;
    }
    Frame frame;
    enter(&frame, function);
    PyObject *object = bind(&frame, arguments + 1, (size_t)given - 1, keywords) ? allocate(function->class, type) : NULL;
    PyObject *result = NULL;
    if (object) {
        set_argument(&frame, frame.used++, object);
        set_argument(&frame, frame.used++, Py_NewRef(type));
        result = run(&frame);
    }
    leave(&frame);
    return result;
}

static PyObject *refuse_to_construct(PyObject *holder, PyObject *Py_UNUSED(arguments), PyObject *Py_UNUSED(keywords)) {
    PyErr_Format(PyExc_TypeError, "%R has no constructor", ((Class *)PyModule_GetState(holder))->type);
    return NULL;
}

static PyMethodDef no_constructor = {
    "__new__", (PyCFunction)(void (*)(void))refuse_to_construct, METH_VARARGS | METH_KEYWORDS, NULL
};

// A method. Python's built-in functions don't bind to an instance, so this wraps one and does.
typedef struct {
    PyObject_HEAD
    PyObject *(*vectorcall)(PyObject *, PyObject *const *, size_t, PyObject *);
    PyObject *function;
} Method;

static PyObject *call_method(PyObject *self, PyObject *const *arguments, size_t given, PyObject *keywords) {
    PyObject *state = PyCFunction_GetSelf(((Method *)self)->function);
    return call(state, arguments, (Py_ssize_t)(given & SIZE_MAX >> 1), keywords);  // the highest bit is a flag
}

static PyObject *call_with_tuple(PyObject *self, PyObject *arguments, PyObject *keywords) {
    return PyObject_Call(((Method *)self)->function, arguments, keywords);
}

static PyObject *bind_method(PyObject *self, PyObject *object, PyObject *Py_UNUSED(type)) {
    return object ? PyObject_CallFunctionObjArgs(bound_method, self, object, NULL) : Py_NewRef(self);
}

// A method looks like the function, but also has `__get__`.
static PyObject *method_attribute(PyObject *self, PyObject *name) {
    PyObject *found = PyObject_GetAttr(((Method *)self)->function, name);
    if (found || !PyErr_ExceptionMatches(PyExc_AttributeError)) return found;
    PyErr_Clear();
    return PyObject_GenericGetAttr(self, name);
}

static void free_method(PyObject *self) {
    PyTypeObject *type = Py_TYPE(self);
    Py_DECREF(((Method *)self)->function);
    PyObject_Free(self);
    Py_DECREF(type);
}

static PyObject *new_method(PyObject *function) {
    Method *method = PyObject_New(Method, (PyTypeObject *)types[METHOD]);
    if (!method) return NULL;
    method->vectorcall = call_method;
    method->function = Py_NewRef(function);
    return (PyObject *)method;
}

// Python 3.11 has this flag, but its headers show it only from 3.12 on.
#define HAVE_VECTORCALL (1UL << 11)
#define OWN_TYPE (Py_TPFLAGS_DEFAULT | Py_TPFLAGS_DISALLOW_INSTANTIATION)

static PyMemberDef method_members[] = {
    {"__vectorcalloffset__", T_PYSSIZET, offsetof(Method, vectorcall), READONLY, NULL}, {0}
};
// Neither needs a `tp_clear`, as whatever holds them has one.
static PyType_Slot cell_slots[] = {{Py_tp_traverse, visit_cell}, {Py_tp_dealloc, free_cell}, {0}};
static PyType_Slot value_slots[] = {{Py_tp_traverse, visit_value}, {Py_tp_dealloc, free_value}, {0}};
static PyType_Slot method_slots[] = {
    {Py_tp_call, call_with_tuple},
    {Py_tp_descr_get, bind_method},
    {Py_tp_getattro, method_attribute},
    {Py_tp_members, method_members},
    {Py_tp_dealloc, free_method},
    {0}
};
static PyMethodDef job_methods[] = {
    {"run", run_job, METH_NOARGS, NULL},
    {"cancel", cancel_job, METH_NOARGS, NULL},
    {"pull", pull, METH_NOARGS, NULL},
    {"has_room", has_room, METH_NOARGS, NULL},
    {"feed", feed, METH_O, NULL},
    {"finish", finish, METH_NOARGS, NULL},
    {0}
};
static PyType_Slot job_slots[] = {
    {Py_tp_traverse, visit_job}, {Py_tp_dealloc, free_job}, {Py_tp_methods, job_methods}, {0}
};
static PyType_Spec type_specs[TYPES] = {
    [CELL] = {"brongersmai.cell", sizeof(Cell), 0, OWN_TYPE | Py_TPFLAGS_HAVE_GC, cell_slots},
    [VALUE] = {"brongersmai.value", sizeof(Value), 0, OWN_TYPE | Py_TPFLAGS_HAVE_GC, value_slots},
    [METHOD] = {
        "brongersmai.method", sizeof(Method), 0, OWN_TYPE | HAVE_VECTORCALL | Py_TPFLAGS_METHOD_DESCRIPTOR, method_slots
    },
    [JOB] = {"brongersmai.job", sizeof(Job), 0, OWN_TYPE | Py_TPFLAGS_HAVE_GC, job_slots},
};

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
    Py_XDECREF(function->classes);
    Py_XDECREF(function->holder);
}

static PyModuleDef function_module = {
    PyModuleDef_HEAD_INIT, .m_name = "function", .m_size = sizeof(Function), .m_free = free_function
};

static void free_class(void *self) {
    Class *class = PyModule_GetState(self);
    Py_XDECREF(class->type);
    Py_XDECREF(class->slot);
    Py_XDECREF(class->variants);
    Py_XDECREF(class->spec);
}

static PyModuleDef class_module = {
    PyModuleDef_HEAD_INIT, .m_name = "class", .m_size = sizeof(Class), .m_free = free_class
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
    PyObject *module, *package, *name, *errors, *trap, *spec, *classes;
    PyObject *made;  // the module's exception classes, by the full name of their Blood type
    // The class that is being made, or NULLs. An enum's variant is a class of its own, with its enum's holder.
    PyObject *holder, *base, *members;
    PyObject *constants;  // functions that make its class attributes, an enum's variants first
    bool variant;
    const char *class_name, *class_doc, *signature;
} Building;

static bool is(const char *text, const char *other) { return strcmp(text, other) == 0; }

// A dict's value, or NULL, with an exception only if the search failed. Python's own function hides that.
static PyObject *find(PyObject *dict, const char *name) {
    PyObject *key = PyUnicode_FromString(name);
    PyObject *found = key ? Py_XNewRef(PyDict_GetItemWithError(dict, key)) : NULL;
    Py_XDECREF(key);
    return found;
}

// Put a value in a dict, and give it up. Without a value, this fails.
static bool put(PyObject *dict, const char *name, PyObject *value) {
    bool good = value && PyDict_SetItemString(dict, name, value) == 0;
    Py_XDECREF(value);
    return good;
}

// The property `name`, given another function: `kind` is "getter", "setter" or "deleter".
static PyObject *add_to_property(PyObject *members, const char *name, const char *kind, PyObject *function) {
    PyObject *property = find(members, name);
    if (!property && !PyErr_Occurred()) property = PyObject_CallNoArgs((PyObject *)&PyProperty_Type);
    PyObject *made = property ? PyObject_CallMethod(property, kind, "O", function) : NULL;
    Py_XDECREF(property);
    return made;
}

// Put a function in the class that is being made.
static bool add_member(Building *building, const char *kind, const char *name, PyObject *function) {
    if (is(kind, "constant") || is(kind, "unit")) {
        return PyDict_SetItemString(building->constants, name, function) == 0;
    }
    if (is(kind, "def") || is(kind, "new")) return PyDict_SetItemString(building->members, name, function) == 0;
    PyObject *member = new_method(function);
    if (member && !is(kind, "method") && !is(kind, "operator")) {
        PyObject *method = member;
        if (is(kind, "classmethod")) {
            PyObject *class_method = attribute("builtins", kind);
            member = class_method ? PyObject_CallFunctionObjArgs(class_method, method, NULL) : NULL;
            Py_XDECREF(class_method);
        } else {
            member = add_to_property(building->members, name, kind, method);
        }
        Py_DECREF(method);
    }
    return put(building->members, name, member);
}

// Whether a kind starts with this word, which is then taken off.
static bool take_word(const char **kind, const char *word) {
    size_t size = strlen(word);
    if (strncmp(*kind, word, size) != 0) return false;
    *kind += size;
    return true;
}

static bool add_function(Building *building, uint64_t unit, const char *kind, const char **spec) {
    bool streams = take_word(&kind, "stream "), asynchronous = take_word(&kind, "async ") || streams;
    PyObject *self = PyModule_Create(&function_module);
    if (!self) return false;
    Function *function = PyModule_GetState(self);
    function->asynchronous = asynchronous;
    function->streams = streams;
    function->operation = unit << UNIT_BITS | strtoull(next(spec), NULL, 10);
    function->errors = Py_NewRef(building->errors);
    function->trap = Py_NewRef(building->trap);
    function->spec = Py_NewRef(building->spec);
    function->classes = Py_NewRef(building->classes);
    function->holder = Py_XNewRef(building->holder);
    function->class = building->holder ? PyModule_GetState(building->holder) : NULL;
    function->operator = is(kind, "operator");
    const char *name = next(spec), *doc = next(spec);
    bool constructs = is(kind, "new") || is(kind, "unit");
    if (is(kind, "new")) building->signature = doc + strlen(name);
    function->method = (PyMethodDef){
        name, (PyCFunction)(void (*)(void))(constructs ? construct : call), METH_FASTCALL | METH_KEYWORDS, doc
    };
    function->rest = function->named = function->input = NOWHERE;
    bool good = true;
    size_t only_keyword = NOWHERE;
    for (const char *parameter; good && *(parameter = next(spec));) {
        if (is(parameter, "/")) {
            function->only_positional = function->count;
        } else if (is(parameter, "*")) {
            only_keyword = function->count;
        } else {
            size_t stars = strspn(parameter, "*");
            if (stars == 1) function->rest = function->count;
            if (stars == 2) function->named = function->count;
            if (take_word(&parameter, "<")) function->input = function->count;
            if (stars && only_keyword == NOWHERE) only_keyword = function->count;
            good = add_parameter(function, parameter + stars, next(spec));
        }
    }
    function->positional = only_keyword < function->count ? only_keyword : function->count;
    PyObject *made = good ? PyCFunction_NewEx(&function->method, self, building->name) : NULL;
    good = made && (building->holder ? add_member(building, kind, name, made)
                                     : PyModule_AddObjectRef(building->module, name, made) == 0);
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

// Add an error of a service's functions. The services of one module share an exception class for the same error, and must
// agree on its base, which each of them reads from its own attribute.
static bool add_error(const Building *building, const char **spec) {
    const char *path = next(spec), *name = next(spec), *base_name = next(spec), *doc = next(spec);
    PyObject *base = attribute("builtins", base_name);
    PyObject *made = base ? find(building->made, path) : NULL;
    bool agreed = !made || PyType_GetSlot((PyTypeObject *)made, Py_tp_base) == base;
    if (!agreed) {
        const char *message = "%s needs the same `base` in `@py.Module(..)` and in `@py.Methods(..)`";
        PyErr_Format(PyExc_TypeError, message, path);
    }
    if (base && !made && !PyErr_Occurred()) made = add_exception(building, name, base, doc);
    Py_XDECREF(base);
    bool good = made && agreed && PyDict_SetItemString(building->made, path, made) == 0
                && PyList_Append(building->errors, made) == 0;
    Py_XDECREF(made);
    return good;
}

// Start a module. The first is the extension itself, without a name. A submodule also goes in `sys.modules`, so
// that `import package.submodule` works.
static bool start_module(Building *building, PyObject *extension, const char **spec) {
    const char *name = next(spec), *doc = next(spec);
    if (*name) {
        PyObject *full = PyUnicode_FromFormat("%S.%s", building->package, name);
        PyObject *submodule = full ? PyImport_AddModuleObject(full) : NULL;
        Py_XDECREF(building->name);
        building->name = full;
        building->module = submodule;  // borrowed: `sys.modules` holds it
        if (PyModule_AddObjectRef(extension, name, submodule) < 0) return false;  // also without a submodule
    }
    Py_XDECREF(building->made);
    building->made = PyModule_SetDocString(building->module, doc) == 0 ? PyDict_New() : NULL;
    return building->made;
}

// Start a class, with this slot and those in the spec. A variant has no slot, and the names of its fields there instead.
static bool start_members(Building *building, const char *name, const char *doc, PyObject *slot, const char **spec) {
    building->class_name = name;
    building->class_doc = doc;
    building->signature = NULL;
    building->members = PyDict_New();
    building->constants = building->members ? PyDict_New() : NULL;
    PyObject *slots = building->constants ? PyList_New(0) : NULL;
    PyObject *names = slots && building->variant ? PyList_New(0) : Py_XNewRef(slots);
    bool good = names && PyDict_SetItemString(building->members, "__module__", building->name) == 0
                && PyDict_SetItemString(building->members, "__slots__", slots) == 0
                && (!slot || PyList_Append(slots, slot) == 0);
    for (const char *field; good && *(field = next(spec));) {
        PyObject *text = PyUnicode_FromString(field);
        good = text && PyList_Append(names, text) == 0;
        Py_XDECREF(text);
    }
    if (good && building->variant) {
        PyObject *enumeration = PyType_GetQualName((PyTypeObject *)building->base);
        good = put(building->members, "__match_args__", PyList_AsTuple(names))
               && put(building->members, "__qualname__", PyUnicode_FromFormat("%U.%s", enumeration, name));
        Py_DECREF(enumeration);
    }
    Py_XDECREF(names);
    Py_XDECREF(slots);
    return good;
}

static bool start_class(Building *building, uint64_t unit, const char **spec) {
    const char *path = next(spec), *name = next(spec), *doc = next(spec), *base = next(spec);
    building->variant = false;
    building->holder = PyModule_Create(&class_module);
    if (!building->holder) return false;
    Class *class = PyModule_GetState(building->holder);
    class->unit = unit;
    class->path = path;
    class->path_size = strlen(path);
    class->spec = Py_NewRef(building->spec);
    class->variants = PyList_New(0);
    // No other class has a slot of this name, so Python refuses to change an instance's `__class__` to another one.
    class->slot = class->variants ? PyUnicode_FromFormat("blood%p", (void *)class) : NULL;
    if (!class->slot || PyDict_SetItemString(building->classes, path, building->holder) < 0) return false;
    building->base = PyObject_GetAttrString(building->module, base);
    if (!building->base && PyErr_ExceptionMatches(PyExc_AttributeError)) {
        PyErr_Clear();
        building->base = attribute("builtins", base);
    }
    return building->base && start_members(building, name, doc, class->slot, spec);
}

// Each class's table, by its unit. Every import shares them, as Blood can't have many. The build counts the units.
static uint64_t tables[BRONGERSMAI_UNITS];

// Take the slot for the value away from the class, so that only the shim has it.
static bool take_slot(Class *class) {
    PyObject *name = class->slot;
    class->slot = PyObject_GetAttr(class->type, name);
    int failed = !class->slot;
    failed |= PyObject_SetAttr(class->type, name, NULL);
    Py_DECREF(name);
    failed |= PyObject_SetAttrString(class->type, "__slots__", NULL);  // or copying would seem to work
    if (failed) return false;
    PyTypeObject *base = (PyTypeObject *)class->type;
    while (PyType_GetFlags(base) & Py_TPFLAGS_HEAPTYPE) base = PyType_GetSlot(base, Py_tp_base);
    class->allocate = (newfunc)PyType_GetSlot(base, Py_tp_new);
    if (!tables[class->unit]) tables[class->unit] = use_table(class, MAKE_TABLE, 0);
    class->table = tables[class->unit];
    return true;
}

// The class attributes whose values Blood makes, which can be instances of the class.
static bool add_constants(const Building *building, const Class *class) {
    PyObject *name, *function;
    Py_ssize_t place = 0;
    while (PyDict_Next(building->constants, &place, &name, &function)) {
        const Function *state = PyModule_GetState(PyCFunction_GetSelf(function));
        bool constructs = state->method.ml_meth == (PyCFunction)(void (*)(void))construct;
        PyObject *value = PyObject_CallFunctionObjArgs(function, constructs ? class->type : NULL, NULL);
        int failed = value ? PyObject_SetAttr(class->type, name, value) : -1;
        if (!failed && constructs) failed = PyList_Append(class->variants, value);
        Py_XDECREF(value);
        if (failed) return false;
    }
    return true;
}

static void forget(PyObject **place) { Py_CLEAR(*place); }

// Make the class that was started, if any.
static bool finish_class(Building *building) {
    if (!building->members) return true;
    Class *class = PyModule_GetState(building->holder);
    const char *name = building->class_name, *signature = building->signature, *doc = building->class_doc;
    bool good = true;
    if (!signature) good = put(building->members, "__new__", PyCFunction_New(&no_constructor, building->holder));
    // Python reads the signature from the first `__doc__` that a class has.
    PyObject *text = signature ? PyUnicode_FromFormat("%s%s%s", name, signature, doc) : PyUnicode_FromString(doc);
    good = put(building->members, "__doc__", text) && good;
    PyObject *type = good ? PyObject_CallFunction((PyObject *)&PyType_Type, "s(O)O", name, building->base, building->members)
                          : NULL;
    text = type ? PyUnicode_FromString(doc) : NULL;
    good = text && PyObject_SetAttrString(type, "__doc__", text) == 0;
    Py_XDECREF(text);
    if (good && building->variant) {
        good = PyList_Append(class->variants, type) == 0 && PyObject_SetAttrString(class->type, name, type) == 0;
    } else if (good) {
        class->type = Py_NewRef(type);
        good = take_slot(class) && add_constants(building, class)
               && PyModule_AddObjectRef(building->module, name, type) == 0;
    }
    Py_XDECREF(type);
    forget(&building->members);
    forget(&building->constants);
    forget(&building->base);
    return good;
}

static bool start_variant(Building *building, const char **spec) {
    const char *name = next(spec), *doc = next(spec);
    building->variant = true;
    building->base = Py_NewRef(((Class *)PyModule_GetState(building->holder))->type);
    return start_members(building, name, doc, NULL, spec);
}

static bool fill(Building *building, PyObject *extension) {
    building->module = extension;
    building->package = PyObject_GetAttrString(extension, "__name__");
    if (!building->package) return false;
    building->name = Py_NewRef(building->package);
    building->classes = PyDict_New();
    building->trap =
        building->classes ? add_exception(building, "BloodTrap", PyExc_BaseException, "A crash in Blood code.") : NULL;
    if (!building->trap) return false;
    Function whole = {.operation = (uint64_t)SPEC_OPERATION, .trap = building->trap};
    Frame frame;
    enter(&frame, &whole);
    building->spec = run(&frame);
    leave(&frame);
    if (!building->spec) return false;
    const char *spec = PyBytes_AsString(building->spec);
    uint64_t units = 0;
    bool good = true;
    while (good && *spec) {
        const char *kind = next(&spec);
        bool module = is(kind, "module"), class = is(kind, "class");
        if (module || class || is(kind, "variant")) good = finish_class(building);
        if (good && (module || class)) {
            forget(&building->holder);
            Py_XDECREF(building->errors);
            building->errors = PyList_New(0);
            good = building->errors && (module ? start_module(building, extension, &spec)
                                               : start_class(building, units, &spec));
            units++;
        } else if (good && is(kind, "variant")) {
            good = start_variant(building, &spec);
        } else if (good && is(kind, "error")) {
            good = add_error(building, &spec);
        } else if (good) {
            good = add_function(building, units - 1, kind, &spec);
        }
    }
    if (good) good = finish_class(building);
    return good;
}

// Make what every module of the extension shares.
static bool prepare(void) {
    if (!kept) kept = PyDict_New();
    if (!bound_method) bound_method = kept ? attribute("types", "MethodType") : NULL;
    bool good = bound_method;
    for (size_t i = 0; good && i < TYPES; i++) {
        if (!types[i]) types[i] = PyType_FromSpec(&type_specs[i]);
        good = types[i];
    }
    return good;
}

static int execute(PyObject *extension) {
    Building building = {0};
    bool good = prepare() && fill(&building, extension);
    PyObject **parts[] = {
        &building.package, &building.name,   &building.errors, &building.trap,    &building.spec,     &building.classes,
        &building.made,    &building.holder, &building.base,   &building.members, &building.constants
    };
    for (size_t i = 0; i < sizeof parts / sizeof *parts; i++) forget(parts[i]);
    return good ? 0 : -1;
}

static PyModuleDef_Slot slots[] = {{Py_mod_exec, execute}, {0}};
static PyModuleDef extension_module = {
    PyModuleDef_HEAD_INIT, .m_name = "extension", .m_size = 0, .m_slots = slots
};

#pragma GCC visibility pop

// The build defines BRONGERSMAI_INIT as `PyInit_` and the module's name.
PyMODINIT_FUNC BRONGERSMAI_INIT(void) { return PyModuleDef_Init(&extension_module); }
