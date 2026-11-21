/*
  Copyright 2021 (c) Hin-Tak Leung <htl10@users.sourceforge.net>
  See The FreeType Project LICENSE for license terms.

  C adaptation of caj2pdf lib/decode_jbig2data_x.cc for the system jbig2dec.
  Build: gcc -I . -Wall -fPIC -shared -o libjbig2codec.so \
      decode_jbig2data_c.c -l:libjbig2dec.so.0
*/

#include <stdint.h>
#include <string.h>
#include "jbig2.h"

static int decode_jbig2data(char *inbuf, int bufsize, char *outptr, int width,
                            int height, int width_in_padded_4bytes,
                            int width_in_padded_bytes)
{
    int row;
    Jbig2Ctx *ctx = jbig2_ctx_new(NULL, JBIG2_OPTIONS_EMBEDDED, NULL, NULL, NULL);
    if (!ctx) return 1;
    jbig2_data_in(ctx, (const unsigned char *)inbuf, (size_t)bufsize);
    jbig2_complete_page(ctx);
    Jbig2Image *image = jbig2_page_out(ctx);
    if (!image)
    {
        jbig2_ctx_free(ctx);
        return 2;
    }
    if (height > 0)
    {
        char *target = outptr + (height - 1) * width_in_padded_4bytes;
        unsigned char *data = image->data;
        for (row = 0; row < height; ++row)
        {
            memcpy(target, data, (size_t)width_in_padded_bytes);
            target -= width_in_padded_4bytes;
            data += image->stride;
        }
    }
    jbig2_release_page(ctx, image);
    jbig2_ctx_free(ctx);
    return 0;
}

int decode_jbig2data_c(char *inbuf, int bufsize, char *outptr, int width,
                       int height, int width_in_padded_4bytes,
                       int width_in_padded_bytes)
{
    return decode_jbig2data(inbuf, bufsize, outptr, width, height,
                            width_in_padded_4bytes, width_in_padded_bytes);
}
