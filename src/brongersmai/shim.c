// The Python side of an extension, and the only code that uses Python.h. Stable ABI, Python 3.11 and later.
//
// Blood sees Python objects as handles into a table of references kept here for each call. The table is released
// when the call returns, also after a trap, so Blood code can neither leak a reference nor use one too late.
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
    PyObject *errors;  // the module's exception classes, in the order the derive numbered them
    PyObject *trap;    // the BloodTrap class
    PyObject *spec;    // the bytes that hold every C string here
} Function;

typedef struct {
    PyObject *type, *value, *trace;
} Error;

enum { INLINE_REFERENCES = 16, INDEX_BITS = 24, SPEC_OPERATION = -1 };

// One call into Blood. A handle is a frame's generation and an index into its references. Generations start again
// after a trillion calls, from 1, so that no handle is 0.
#define LAST_GENERATION (UINT64_MAX >> INDEX_BITS)
typedef struct Frame {
    struct Frame *outer;
    const Function *function;
    PyThreadState *released;  // set while the GIL is released
    bool misused;             // Python was used while the GIL was released
    Error error;
    uint64_t generation;
    size_t used, room;
    PyObject **references;
    PyObject *inline_references[INLINE_REFERENCES];
} Frame;

static _Thread_local Frame *top;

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
    PyObject **references = room >> INDEX_BITS ? NULL : PyMem_Calloc(room, sizeof *references);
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
    top->references[top->used] = object;
    return top->generation << INDEX_BITS | top->used++;
}

static size_t index_of(uint64_t handle) { return handle & ((1 << INDEX_BITS) - 1); }

// The object behind a handle, borrowed, or NULL with the error kept.
static PyObject *object_of(uint64_t handle) {
    size_t index = index_of(handle);
    if (handle >> INDEX_BITS == top->generation && index < top->used) return top->references[index];
    PyErr_SetString(PyExc_ReferenceError, "Blood used a Python object after the call it belonged to");
    keep_error();
    return NULL;
}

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
    PyObject *object = may_use_python() ? object_of(handle) : NULL;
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
    PyObject *object = may_use_python() ? object_of(handle) : NULL;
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

// Refuse an argument: `why` is 0 for its type, 1 for its range, 2 for its value.
void bpy_refuse(uint64_t argument, uint32_t why, const char *text, size_t size) {
    PyObject *object = may_use_python() ? object_of(argument) : NULL;
    if (!object || index_of(argument) >= top->function->count) return;
    PyObject *name = top->function->parameters[index_of(argument)].name;
    PyObject *reason = PyUnicode_FromStringAndSize(text, (Py_ssize_t)size);
    PyObject *type = why == 0 && reason ? PyType_GetName(Py_TYPE(object)) : NULL;
    if (type) {
        PyErr_Format(PyExc_TypeError, "argument '%U': expected %U, got %U", name, reason, type);
    } else if (why != 0 && reason) {
        PyErr_Format(why == 1 ? PyExc_OverflowError : PyExc_ValueError, "argument '%U': %U", name, reason);
    }
    Py_XDECREF(type);
    Py_XDECREF(reason);
    keep_error();
}

// Fail the call with the exception class made for the operation's error number `index`.
void bpy_raise(uint64_t index, const char *text, size_t size) {
    if (!may_use_python()) return;
    PyObject *class = PyList_GetItem(top->function->errors, (Py_ssize_t)index);
    PyObject *message = class ? PyUnicode_FromStringAndSize(text, (Py_ssize_t)size) : NULL;
    if (message) PyErr_SetObject(class, message);
    Py_XDECREF(message);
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

static void enter(Frame *frame, const Function *function) {
    static uint64_t generation;  // guarded by the GIL
    generation = generation % LAST_GENERATION + 1;
    *frame = (Frame){.outer = top, .function = function, .generation = generation, .room = INLINE_REFERENCES};
    frame->references = frame->inline_references;
    top = frame;
}

static PyObject *run(Frame *frame) {
    uint64_t result = brongersmai_dispatch(frame->function->operation, frame->generation << INDEX_BITS);
    int32_t trapped = blood_last_trap_code();
    attach(frame);  // a trap skips the operation's own
    PyObject *object = NULL;
    if (trapped) {
        PyErr_Format(frame->function->trap, "%s", blood_last_trap_msg());
    } else if (frame->misused) {
        PyErr_SetString(PyExc_RuntimeError, "Blood used Python while the GIL was released");
    } else if (result) {
        object = Py_NewRef(object_of(result));
    } else if (frame->error.type) {
        PyErr_Restore(frame->error.type, frame->error.value, frame->error.trace);
        frame->error = (Error){0};
    } else {
        PyErr_SetString(PyExc_SystemError, "Blood returned neither a value nor an error");
    }
    return object;
}

// Last, as releasing an object can run Python code, which can call Blood again.
static void leave(Frame *frame) {
    top = frame->outer;
    for (size_t i = 0; i < frame->used; i++) Py_XDECREF(frame->references[i]);
    if (frame->references != frame->inline_references) PyMem_Free(frame->references);
    Py_XDECREF(frame->error.type);
    Py_XDECREF(frame->error.value);
    Py_XDECREF(frame->error.trace);
}

// Put the arguments in the frame's first references, as Python does for its own functions.
static bool bind(Frame *frame, PyObject *const *arguments, size_t given, PyObject *keywords) {
    const Function *function = frame->function;
    const char *name = function->method.ml_name;
    if (given > function->positional) {
        PyErr_Format(
            PyExc_TypeError, "%s() takes at most %zu positional arguments (%zu given)", name, function->positional, given
        );
        return false;
    }
    if (function->count > frame->room && !grow(frame, function->count)) return false;
    frame->used = function->count;
    for (size_t i = 0; i < given; i++) frame->references[i] = Py_NewRef(arguments[i]);
    Py_ssize_t named = keywords ? PyTuple_Size(keywords) : 0;
    for (Py_ssize_t k = 0; k < named; k++) {
        PyObject *keyword = PyTuple_GetItem(keywords, k);
        size_t i = function->only_positional;
        while (i < function->count && PyUnicode_Compare(keyword, function->parameters[i].name) != 0) i++;
        if (i == function->count) {
            PyErr_Format(PyExc_TypeError, "%s() got an unexpected keyword argument '%U'", name, keyword);
            return false;
        }
        if (frame->references[i]) {
            PyErr_Format(PyExc_TypeError, "%s() got multiple values for argument '%U'", name, keyword);
            return false;
        }
        frame->references[i] = Py_NewRef(arguments[given + (size_t)k]);
    }
    for (size_t i = given; i < function->count; i++) {
        if (frame->references[i]) continue;
        if (!function->parameters[i].fallback) {
            PyErr_Format(PyExc_TypeError, "%s() missing required argument '%U'", name, function->parameters[i].name);
            return false;
        }
        frame->references[i] = Py_NewRef(function->parameters[i].fallback);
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
    bool good = true;
    size_t only_keyword = SIZE_MAX;
    for (const char *parameter; good && *(parameter = next(spec));) {
        if (strcmp(parameter, "/") == 0) {
            function->only_positional = function->count;
        } else if (strcmp(parameter, "*") == 0) {
            only_keyword = function->count;
        } else {
            good = add_parameter(function, parameter, next(spec));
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
    bool good = fill(&building, extension);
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
