/* Sampled ODE solvers: use inputs acquired at the preceding sample. */
static uint64_t dynamics_compute(Sim *s,size_t i,uint64_t a,uint64_t b,uint64_t old) {
    Node *n=&s->nodes[i];
    uint64_t t=s->storage[i].aux,period=s->time-t;s->storage[i].aux=s->time;
    double h=(double)period*1e-12,x=real(old),u=real(s->storage[i].held_a),v=real(s->storage[i].held_b),p=real(n->param);
    (void)a;(void)b;
    if(n->kind==INTEGRATOR)return bits(x+h*u);
    if(n->kind==LINEAR_STATE) {
        /* x' = coefficient*x + param*u; exact for held input. */
        double z=n->coefficient*h;
        return bits(x*exp(z)+(z==0?h:expm1(z)/n->coefficient)*p*u);
    }
    double k1=n->real_fn(u,v,t,x,p);
    double x2=x+h*k1/2;if(!isfinite(k1)||!isfinite(x2))return bits(NAN);
    double k2=n->real_fn(u,v,t+period/2,x2,p);
    double x3=x+h*k2/2;if(!isfinite(k2)||!isfinite(x3))return bits(NAN);
    double k3=n->real_fn(u,v,t+period/2,x3,p);
    double x4=x+h*k3;if(!isfinite(k3)||!isfinite(x4))return bits(NAN);
    double k4=n->real_fn(u,v,s->time,x4,p);
    return bits(x+h*(k1+2*k2+2*k3+k4)/6);
}

/* Coupled linear state space RK4, one held scalar input, up to 32 states. */
static int derivative(const Node *n,size_t dim,const double *x,double u,double *f) {
    for(size_t i=0;i<dim;i++){
        if(!isfinite(x[i]))return 0;
        f[i]=real(n->table[dim*dim+i])*u;
        for(size_t j=0;j<dim;j++)f[i]+=real(n->table[i*dim+j])*x[j];
        if(!isfinite(f[i]))return 0;
    }
    return 1;
}
static uint64_t state_space_edge(Sim *s,size_t i,double u) {
    Node *n=&s->nodes[i];Storage *m=&s->storage[i];size_t dim=m->depth;
    u=real(m->held_a);
    double h=(double)(s->time-m->aux)*1e-12;m->aux=s->time;
    double x[32],stage[32],k1[32],k2[32],k3[32],k4[32];
    for(size_t j=0;j<dim;j++)x[j]=real(m->words[j]);
    if(!derivative(n,dim,x,u,k1))return bits(NAN);
    for(size_t j=0;j<dim;j++)stage[j]=x[j]+h*k1[j]/2;
    if(!derivative(n,dim,stage,u,k2))return bits(NAN);
    for(size_t j=0;j<dim;j++)stage[j]=x[j]+h*k2[j]/2;
    if(!derivative(n,dim,stage,u,k3))return bits(NAN);
    for(size_t j=0;j<dim;j++)stage[j]=x[j]+h*k3[j];
    if(!derivative(n,dim,stage,u,k4))return bits(NAN);
    for(size_t j=0;j<dim;j++)m->words[j]=bits(x[j]+h*(k1[j]+2*k2[j]+2*k3[j]+k4[j])/6);
    return m->words[0];
}
