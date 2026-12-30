// Phase 0 prototype, kept as reference: owns every PyObject reference handed to Blood. Stable ABI, 3.11+.
#define PY_SSIZE_T_CLEAN
#define Py_LIMITED_API 0x030b0000
#include <Python.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

extern uint64_t demo_raw(uint64_t op, const uint64_t *args, size_t n);
extern int32_t blood_last_trap_code(void);
extern const char *blood_last_trap_msg(void);

// Per-call reference frame: released on return whether or not the Blood call trapped.
typedef struct Frame { struct Frame *prev; PyThreadState *saved; size_t n, cap; PyObject **v; PyObject *inl[16]; } Frame;
static _Thread_local Frame *top;
static PyObject *Trap;

static uint64_t own(PyObject *o) {
  if (!o) return 0;
  Frame *f = top;
  if (f->n == f->cap) {
    size_t c = f->cap * 2; PyObject **v = PyMem_Malloc(c * sizeof *v);
    if (!v) { Py_DECREF(o); PyErr_NoMemory(); return 0; }
    memcpy(v, f->v, f->n * sizeof *v); if (f->v != f->inl) PyMem_Free(f->v);
    f->v = v; f->cap = c;
  }
  f->v[f->n++] = o;
  return (uint64_t)(uintptr_t)o;
}
#define O(h) ((PyObject *)(uintptr_t)(h))
uint32_t bpy_kind(uint64_t h) { return PyLong_Check(O(h)) ? 1 : PyUnicode_Check(O(h)) ? 2 : 0; }
uint64_t bpy_none(void) { Py_INCREF(Py_None); return own(Py_None); }
uint64_t bpy_from_i64(int64_t v) { return own(PyLong_FromLongLong(v)); }
int64_t bpy_as_i64(uint64_t h) { return PyLong_AsLongLong(O(h)); }
uint64_t bpy_from_str(const uint8_t *p, size_t n) { return own(PyUnicode_FromStringAndSize((const char *)p, (Py_ssize_t)n)); }
uint64_t bpy_str_len(uint64_t h) { Py_ssize_t n = 0; return PyUnicode_AsUTF8AndSize(O(h), &n) ? (uint64_t)n : 0; }
uint64_t bpy_str_copy(uint64_t h, uint8_t *out, size_t cap) {
  Py_ssize_t n = 0; const char *s = PyUnicode_AsUTF8AndSize(O(h), &n);
  if (!s || (size_t)n > cap) return 0; memcpy(out, s, (size_t)n); return (uint64_t)n;
}
uint64_t bpy_call1(uint64_t f, uint64_t a) { return own(PyObject_CallFunctionObjArgs(O(f), O(a), NULL)); }
uint64_t bpy_temp(void) { return own(PyList_New(0)); }
uint64_t bpy_raise(const uint8_t *p, size_t n) { PyObject *m = PyUnicode_FromStringAndSize((const char *)p, (Py_ssize_t)n); if (m) { PyErr_SetObject(PyExc_ValueError, m); Py_DECREF(m); } return 0; }
uint32_t bpy_detach(void) { top->saved = PyEval_SaveThread(); return 0; }
uint32_t bpy_attach(void) { PyEval_RestoreThread(top->saved); top->saved = NULL; return 0; }

typedef uint64_t (*entry)(uint64_t, const uint64_t *, size_t);
PyObject *bpy_enter(entry fn, uint64_t op, PyObject *const *a, size_t n) {
  Frame f; f.prev = top; f.saved = NULL; f.n = 0; f.cap = 16; f.v = f.inl; top = &f;
  uint64_t r = fn(op, (const uint64_t *)a, n);
  int32_t code = blood_last_trap_code();
  if (f.saved) PyEval_RestoreThread(f.saved);  // trapped while detached
  PyObject *out = NULL;
  if (code) { PyErr_Clear(); PyErr_SetString(Trap, blood_last_trap_msg()); }
  else if (r && !PyErr_Occurred()) { out = O(r); Py_INCREF(out); }
  else if (!PyErr_Occurred()) PyErr_SetString(PyExc_SystemError, "Blood returned no value and no error");
  for (size_t i = 0; i < f.n; i++) Py_DECREF(f.v[i]);
  if (f.v != f.inl) PyMem_Free(f.v);
  top = f.prev;
  return out;
}

// Functions built from the derived spec: "name(p1, p2)\tdoc\n"
extern uint64_t demo_dispatch(uint64_t op, const uint64_t *args, size_t n);
extern uint64_t demo_spec(uint8_t *out, size_t n);
enum { MAXP = 8 };
typedef struct { PyMethodDef def; uint64_t op; int np; PyObject *names[MAXP]; char doc[512]; char name[64]; } Fn;
static PyObject *fn_call(PyObject *self, PyObject *const *a, Py_ssize_t n, PyObject *kw) {
  Fn *f = PyCapsule_GetPointer(self, NULL); PyObject *v[MAXP] = {0};
  if (n > f->np) return PyErr_Format(PyExc_TypeError, "%s() takes %d arguments but %zd were given", f->name, f->np, n);
  for (Py_ssize_t i = 0; i < n; i++) v[i] = a[i];
  Py_ssize_t nk = kw ? PyTuple_Size(kw) : 0;
  for (Py_ssize_t k = 0; k < nk; k++) {
    PyObject *key = PyTuple_GetItem(kw, k); int i = 0;
    for (; i < f->np; i++) if (PyUnicode_Compare(key, f->names[i]) == 0) break;
    if (i == f->np) return PyErr_Format(PyExc_TypeError, "%s() got an unexpected keyword argument '%U'", f->name, key);
    if (v[i]) return PyErr_Format(PyExc_TypeError, "%s() got multiple values for argument '%U'", f->name, key);
    v[i] = a[n + k];
  }
  for (int i = 0; i < f->np; i++) if (!v[i]) return PyErr_Format(PyExc_TypeError, "%s() missing argument '%U'", f->name, f->names[i]);
  return bpy_enter(demo_dispatch, f->op, v, (size_t)f->np);
}
static int add_functions(PyObject *m) {
  static char spec[8192]; uint64_t n = demo_spec((uint8_t *)spec, sizeof spec - 1); spec[n] = 0;
  uint64_t op = 0;
  for (char *line = spec, *end; (end = strchr(line, '\n')); line = end + 1, op++) {
    *end = 0; char *par = strchr(line, '('), *tab = strchr(line, '\t'); Fn *f = PyMem_Calloc(1, sizeof *f); if (!f) return -1;
    f->op = op; memcpy(f->name, line, (size_t)(par - line)); *tab = 0;
    snprintf(f->doc, sizeof f->doc, "%s\n--\n\n%s", line, tab + 1);
    char *p = par + 1; *strrchr(p, ')') = 0;
    for (char *t = strtok(p, ", "); t; t = strtok(NULL, ", ")) f->names[f->np++] = PyUnicode_InternFromString(t);
    f->def = (PyMethodDef){f->name, (PyCFunction)(void (*)(void))fn_call, METH_FASTCALL | METH_KEYWORDS, f->doc};
    PyObject *cap = PyCapsule_New(f, NULL, NULL), *o = cap ? PyCFunction_NewEx(&f->def, cap, NULL) : NULL;
    Py_XDECREF(cap); if (!o || PyModule_AddObjectRef(m, f->name, o) < 0) return -1; Py_DECREF(o);
  }
  return 0;
}

#define OP(name, id) static PyObject *name(PyObject *m, PyObject *const *a, Py_ssize_t n) { (void)m; return bpy_enter(demo_raw, id, a, (size_t)n); }
OP(add, 0) OP(trap, 1) OP(trap_refs, 2) OP(trap_detached, 3) OP(call1, 4) OP(ident, 5) OP(trap_heap, 6) OP(use_heap, 7)
#define M(name) {#name, (PyCFunction)(void (*)(void))name, METH_FASTCALL, NULL}
static PyMethodDef methods[] = {M(add), M(trap), M(trap_refs), M(trap_detached), M(call1), M(ident), M(trap_heap), M(use_heap), {0}};
extern uint64_t demo_table_new(void), demo_counter_new(uint64_t, int64_t), demo_counter_call(uint64_t, const uint64_t *, size_t);
extern void demo_counter_drop(uint64_t, uint64_t);
static uint64_t table;
typedef struct { PyObject_HEAD uint64_t key; } Counter;
static PyObject *counter_new(PyTypeObject *t, PyObject *a, PyObject *k) {
  long long n = 0; if (!PyArg_ParseTuple(a, "|L", &n)) return NULL;
  allocfunc alloc = (allocfunc)PyType_GetSlot(t, Py_tp_alloc); Counter *o = (Counter *)alloc(t, 0); if (!o) return NULL;
  o->key = demo_counter_new(table, n);
  if (!o->key) { Py_DECREF(o); PyErr_SetString(PyExc_MemoryError, "no slot"); return NULL; }
  return (PyObject *)o;
}
static void counter_dealloc(PyObject *o) {
  PyTypeObject *t = Py_TYPE(o); if (((Counter *)o)->key) demo_counter_drop(table, ((Counter *)o)->key);
  freefunc fr = (freefunc)PyType_GetSlot(t, Py_tp_free); fr(o); Py_DECREF(t);
}
static PyObject *counter_inc(PyObject *o, PyObject *_) { PyObject *a[2] = {(PyObject *)table, (PyObject *)((Counter *)o)->key}; return bpy_enter(demo_counter_call, 0, a, 2); }
static PyObject *counter_with(PyObject *o, PyObject *const *x, Py_ssize_t n) { if (n != 2) return PyErr_Format(PyExc_TypeError, "2 args"); PyObject *a[4] = {(PyObject *)table, (PyObject *)((Counter *)o)->key, x[0], x[1]}; return bpy_enter(demo_counter_call, 1, a, 4); }
static PyMethodDef counter_methods[] = {{"inc", counter_inc, METH_NOARGS, NULL}, {"with_", (PyCFunction)(void (*)(void))counter_with, METH_FASTCALL, NULL}, {0}};
static PyType_Slot counter_slots[] = {{Py_tp_new, counter_new}, {Py_tp_dealloc, counter_dealloc}, {Py_tp_methods, counter_methods}, {0}};
static PyType_Spec counter_spec = {"demo.Counter", sizeof(Counter), 0, Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE, counter_slots};
static int exec_mod(PyObject *m) {
  if (!table && !(table = demo_table_new())) return -1;
  PyObject *ct = PyType_FromSpec(&counter_spec); if (!ct || PyModule_AddObjectRef(m, "Counter", ct) < 0) return -1; Py_DECREF(ct);
  if (!Trap) Trap = PyErr_NewException("demo.BloodTrap", PyExc_BaseException, NULL);
  if (add_functions(m) < 0) return -1;
  return Trap ? PyModule_AddObjectRef(m, "BloodTrap", Trap) : -1;
}
static PyModuleDef_Slot slots[] = {{Py_mod_exec, exec_mod}, {0}};
static PyModuleDef def = {PyModuleDef_HEAD_INIT, "demo", NULL, 0, methods, slots, NULL, NULL, NULL};
PyMODINIT_FUNC PyInit_demo(void) { return PyModuleDef_Init(&def); }
