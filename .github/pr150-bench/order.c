#define Py_LIMITED_API 0x030b0000
#include <Python.h>
static PyObject *fill(PyObject *self, PyObject *args) {
    PyObject *src,*templ;
    int mode, block;
    if (!PyArg_ParseTuple(args, "OOii", &src,&templ,&mode,&block))return NULL;
    Py_ssize_t n=PyList_Size(src);
    if (n<=0 || block<=0 || n%block != 0) return NULL;
    PyObject *out=PyList_New(mode==3?0:n);
    if (!out) return NULL;
    for (Py_ssize_t base=0; base<n; base+=block) {
        if (base%1024==0 && PyErr_CheckSignals()<0)goto error;
        for (int j=0; j<block; ++j){
            Py_ssize_t i=base+j;
            if (mode==1) i=base+block-1-j;
            if (mode==2) i=n-base-block+j;
            if (mode==4) i=base+(j%2)*(block/2)+j/2;
            if (mode==5) i=base+(j%16)*(block/16)+j/16;
            PyObject *newdict=PyDict_Copy(templ);
            if (!newdict)goto error;
            if (mode==3) {
                int rc=PyList_Append(out,newdict);Py_DECREF(newdict);if(rc<0)goto error;
            }else if(PyList_SetItem(out,i,newdict)<0)goto error;
        }
    }
    return out;
error:
    Py_DECREF(out);return NULL;
}
static PyMethodDef funcs[]={{"fill",fill,METH_VARARGS,"Measure filling orders"},{NULL}};
static struct PyModuleDef module={PyModuleDef_HEAD_INIT,"order",NULL,-1,funcs};
PyMODINIT_FUNC PyInit_order(void){return PyModule_Create(&module);}
