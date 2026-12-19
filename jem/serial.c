/* Native, clock-ticked digital serial links. UART 8N1, SPI modes 0..3. */
static void uart_tx(Node *n,uint64_t *o,int put,uint64_t a){
    uint64_t rate=n->table[6];
    if(put){o[16]=(a&255)<<1|UINT64_C(512);o[17]=0;o[18]=rate;o[SO_BUSY]=1;o[SO_DATA]=0;}
    else if(o[SO_BUSY]&&--o[18]==0){
        if(++o[17]==10){o[SO_BUSY]=0;o[SO_DATA]=1;}
        else{o[SO_DATA]=(o[16]>>o[17])&1;o[18]=rate;}
    }
    o[SO_READY]=!o[SO_BUSY];
}
static void uart_rx(Node *n,uint64_t *o,int take,uint64_t a){
    uint64_t rate=n->table[6];if(take)o[SO_VALID]=0;
    if(!o[16]){if(!a){o[16]=1;o[17]=rate/2;}}
    else if(--o[17]==0){
        if(o[16]==1){if(a){o[16]=0;return;}o[18]=0;o[16]=2;o[17]=rate;}
        else if(o[16]<=9){o[18]|=(a&1)<<(o[16]-2);o[16]++;o[17]=rate;}
        else {
            if(o[SO_VALID])o[SO_OVERRUN]=1;
            else{o[SO_DATA]=o[18];o[SO_FRAME]=!a;o[SO_VALID]=1;}
            o[16]=0;
        }
    }
}
static void spi_master(Node *n,uint64_t *o,int put,int take,uint64_t a,uint64_t miso){
    const uint64_t *t=n->table;unsigned width=n->input_width;unsigned cpol=t[11]>>1,cpha=t[11]&1;
    if(take)o[SO_VALID]=0;
    if(put){
        o[16]=a;o[17]=0;o[18]=0;o[19]=t[6];o[SO_BUSY]=1;o[SO_CS]=0;o[SO_SCLK]=cpol;
        o[SO_MOSI]=cpha?0:(a>>(width-1))&1;
    }else if(o[SO_BUSY]&&--o[19]==0){
        int leading=o[SO_SCLK]==cpol;o[SO_SCLK]^=1;o[19]=t[6];
        if(leading){
            if(cpha)o[SO_MOSI]=(o[16]>>(width-1-o[18]))&1;
            else o[17]=(o[17]<<1)|(miso&1);
        }else{
            if(cpha)o[17]=(o[17]<<1)|(miso&1);
            if(++o[18]==width){o[SO_BUSY]=0;o[SO_CS]=1;o[SO_DATA]=o[17];o[SO_VALID]=1;}
            else if(!cpha)o[SO_MOSI]=(o[16]>>(width-1-o[18]))&1;
        }
    }
    o[SO_READY]=!o[SO_BUSY]&&!o[SO_VALID];
}
static void spi_slave(Node *n,uint64_t *o,int take,uint64_t a,uint64_t mosi,uint64_t clk,uint64_t cs){
    unsigned width=n->input_width,cpol=n->table[11]>>1,cpha=n->table[11]&1;
    if(take)o[SO_VALID]=0;
    /* Observe sampled edges, CS assertion starts one word. */
    if(o[16]&&!cs){o[17]=clk;o[18]=a;o[19]=0;o[20]=0;o[SO_MISO]=cpha?0:(a>>(width-1))&1;}
    if(!cs&&!o[16]&&clk!=o[17]&&o[20]<width){
        int leading=clk!=cpol;
        if(leading==!cpha){
            o[19]=(o[19]<<1)|(mosi&1);o[20]++;
            if(o[20]==width){
                if(o[SO_VALID])o[SO_OVERRUN]=1;
                else{o[SO_DATA]=o[19];o[SO_VALID]=1;}
            }
        }else o[SO_MISO]=(o[18]>>(width-1-o[20]))&1;
    }
    /* In CPHA=1 the last sample edge can coincide with deselection as
       observed by a slower/slaved fabric clock; capture it before CS high. */
    if(cs&&!o[16]&&cpha&&clk==cpol&&o[17]!=clk&&o[20]==width-1){
        o[19]=(o[19]<<1)|(mosi&1);
        if(o[SO_VALID])o[SO_OVERRUN]=1;else{o[SO_DATA]=o[19];o[SO_VALID]=1;}
    }
    o[16]=cs;o[17]=clk;
}
