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

typedef struct {
  PyObject_HEAD
  PyObject *templ;
  Py_ssize_t remaining;
} Copier;
static PyObject *next_item(PyObject *self){
    Copier *state=(Copier*)self;
    if (!state->remaining) return NULL;
    if ((state->remaining & 1023)==0 && PyErr_CheckSignals()<0) return NULL;
    state->remaining--;
    return PyDict_Copy(state->templ);
}
static Py_ssize_t length(PyObject *self){
    return ((Copier*)self)->remaining;
}
static PyType_Slot iter_slots[]={
    {Py_tp_iter, (void*)PyObject_SelfIter},
    {Py_tp_iternext, (void*)next_item},
    {Py_sq_length,(void*)length},
    {0,NULL}
};
static PyType_Spec iter_spec = {"order.Copier",sizeof(Copier),0,Py_TPFLAGS_DEFAULT,iter_slots};
static PyObject *bulk(PyObject *self,PyObject *args) {
    PyObject *templ;
    Py_ssize_t n;
    int mode;
    if(!PyArg_ParseTuple(args, "Oni", &templ, &n, &mode))return NULL;
    static PyTypeObject *t=NULL;
    if (!t) t=(PyTypeObject*)PyType_FromSpec(&iter_spec);
    if (!t)return NULL;
    if(mode==1){
        Copier *state=(Copier*)PyType_GenericAlloc(t,0);
        if(!state)return NULL;
        state->templ=templ;
        state->remaining=n;
        PyObject *out=PySequence_List((PyObject*)state);
        state->remaining=0;
        Py_DECREF(state);
        return out;
    }
    PyObject *out=PyList_New(mode==2?0:n);
    if(!out)return NULL;
    for(Py_ssize_t i=0;i<n;i++){
        if ((i & 1023)==0 && PyErr_CheckSignals()<0)goto fail;
        PyObject *obj=PyDict_Copy(templ);
        if(!obj)goto fail;
        if(mode==2){
            int result=PyList_Append(out,obj);Py_DECREF(obj);
            if(result<0)goto fail;
        }else if(PyList_SetItem(out,i,obj)<0)goto fail;
    }
    return out;
fail:
    Py_DECREF(out);return NULL;
}

static PyMethodDef funcs[]={{"bulk",bulk,METH_VARARGS,"Iterator materialization"},{"fill",fill,METH_VARARGS,"Measure filling orders"},{NULL}};
static struct PyModuleDef module={PyModuleDef_HEAD_INIT,"order",NULL,-1,funcs};
PyMODINIT_FUNC PyInit_order(void){return PyModule_Create(&module);}
