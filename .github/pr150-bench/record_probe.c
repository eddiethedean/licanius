#define Py_LIMITED_API 0x030b0000
#include <Python.h>

static int check(PyObject *src, Py_ssize_t i, PyObject *key, PyObject *val) {
    PyObject *k = NULL, *v = NULL;
    Py_ssize_t p = 0;
    PyObject *row = PyList_GetItem(src, i);
    return row && PyDict_CheckExact(row) && PyDict_Size(row)==1 &&
        PyDict_Next(row,&p,&k,&v) && k==key && v==val;
}

static PyObject *probe(PyObject *self, PyObject *args) {
    PyObject *src, *ref, *key, *val;
    int mode;
    if (!PyArg_ParseTuple(args,"OOi",&src,&ref,&mode)) return NULL;
    Py_ssize_t len = PyList_Size(src);
    Py_ssize_t p = 0;
    if (len < 1 || !PyDict_Next(ref,&p,&key,&val)) return NULL;
    if (mode==0 || mode==1 || mode==2 || mode==9) {
        for (Py_ssize_t i=0;i<len;i++) {
            if (!check(src,i,key,val)) { PyErr_SetString(PyExc_ValueError,"unexpected row"); return NULL; }
        }
        if (mode==0) Py_RETURN_NONE;
    }
    PyObject *output = PyList_New(mode==7 ? 0 : len);
    if (!output) return NULL;
    for (Py_ssize_t i=0;i<len;i++) {
        if (mode==3 && !check(src,i,key,val)) goto error;
        PyObject *item;
        if (mode==2 || mode==4) {
            item = PyDict_New();
            if (!item || PyDict_SetItem(item,key,val)<0) { Py_XDECREF(item); goto error; }
        } else if (mode==6) {
            item = PyDict_New();
        } else if (mode==8) {
            item = PyDict_New();
            if (!item || PyDict_Update(item,ref)<0) { Py_XDECREF(item); goto error; }
        } else if (mode==9) {
            item = PyDict_Copy(PyList_GetItem(src,i));
        } else {
            item = PyDict_Copy(ref);
        }
        if (!item) goto error;
        if (mode==7) {
            int rc = PyList_Append(output,item);
            Py_DECREF(item);
            if (rc < 0) goto error;
        } else if (PyList_SetItem(output,i,item)<0) goto error;
    }
    return output;
error:
    Py_DECREF(output);
    return NULL;
}

static PyMethodDef funcs[]={{"probe",probe,METH_VARARGS,"Allocation probe"},{NULL}};
static struct PyModuleDef module={PyModuleDef_HEAD_INIT,"record_probe",NULL,-1,funcs};
PyMODINIT_FUNC PyInit_record_probe(void) {return PyModule_Create(&module);}

