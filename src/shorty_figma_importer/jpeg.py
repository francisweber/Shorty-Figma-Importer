"""Bounded baseline/progressive JPEG marker validation; no decoding or re-encoding."""
from struct import unpack_from


def _orientation(payload):
    if not payload.startswith(b'Exif\0\0'):return
    t=payload[6:];order=t[:2]
    if order not in (b'II',b'MM'):raise ValueError('Invalid JPEG EXIF byte order')
    endian='<' if order==b'II' else '>'
    if len(t)<8 or unpack_from(endian+'H',t,2)[0]!=42:raise ValueError('Invalid JPEG EXIF header')
    at=unpack_from(endian+'I',t,4)[0]
    if at+2>len(t):raise ValueError('Truncated JPEG EXIF directory')
    count=unpack_from(endian+'H',t,at)[0]
    if at+2+12*count+4>len(t):raise ValueError('Truncated JPEG EXIF entries')
    for i in range(count):
        pos=at+2+i*12;tag,kind,n=unpack_from(endian+'HHI',t,pos)
        if tag==274:
            if kind!=3 or n!=1:raise ValueError('Unsupported JPEG EXIF orientation encoding')
            if unpack_from(endian+'H',t,pos+8)[0]!=1:raise ValueError('JPEG EXIF orientation needs explicit projection')


def jpeg_dimensions(data):
    """Validate complete marker/scan framing and dimensions, not entropy checksums.

    JPEG has no PNG-like content CRC. Browser decoding is additionally checked in
    previews; malformed compressed codes beyond marker structure cannot be proven
    valid by this deliberately dependency-free metadata reader.
    """
    if not isinstance(data,bytes) or not data.startswith(b'\xff\xd8'):raise ValueError('Invalid JPEG signature')
    pos=2;size=None;components=None;scans=0;in_scan=False
    while pos<len(data):
        if in_scan:
            marker_at=data.find(b'\xff',pos)
            if marker_at<0:raise ValueError('JPEG scan has no end marker')
            pos=marker_at
        if data[pos]!=255:raise ValueError('Invalid JPEG marker framing')
        pos+=1
        while pos<len(data)and data[pos]==255:pos+=1
        if pos>=len(data):raise ValueError('Truncated JPEG marker')
        marker=data[pos];pos+=1
        if in_scan and (marker==0 or 0xd0<=marker<=0xd7):continue
        in_scan=False
        if marker==0xd9:
            if not size or not scans or pos!=len(data):raise ValueError('Incomplete JPEG or trailing data')
            return size
        if marker in (0,0xd8) or 0xd0<=marker<=0xd7:raise ValueError('Unexpected JPEG marker')
        if marker==1:continue
        if pos+2>len(data):raise ValueError('Truncated JPEG segment length')
        length=unpack_from('>H',data,pos)[0]
        if length<2 or pos+length>len(data):raise ValueError('Invalid JPEG segment length')
        payload=data[pos+2:pos+length];pos+=length
        if marker==0xe1:_orientation(payload)
        if marker in (0xc0,0xc1,0xc2,0xc3,0xc5,0xc6,0xc7,0xc9,0xca,0xcb,0xcd,0xce,0xcf):
            if marker not in (0xc0,0xc2):raise ValueError('Unsupported JPEG coding process')
            if size is not None or len(payload)<6:raise ValueError('Invalid JPEG frame')
            precision,h,w,n=unpack_from('>BHHB',payload)
            if precision!=8 or not h or not w or n not in (1,3) or len(payload)!=6+3*n:raise ValueError('Unsupported JPEG frame dimensions/components')
            components={payload[6+i*3]for i in range(n)}
            if len(components)!=n:raise ValueError('Duplicate JPEG component')
            for i in range(n):
                sampling=payload[7+3*i]
                if not 1<=sampling>>4<=4 or not 1<=sampling&15<=4:raise ValueError('Invalid JPEG sampling')
            size=[w,h]
        elif marker==0xda:
            if not size or not payload:raise ValueError('JPEG scan before frame')
            n=payload[0]
            if not 1<=n<=len(components) or len(payload)!=1+2*n+3:raise ValueError('Invalid JPEG scan header')
            refs=[payload[1+i*2]for i in range(n)]
            if len(set(refs))!=n or not set(refs)<=components:raise ValueError('Invalid JPEG scan components')
            scans+=1;in_scan=True
    raise ValueError('JPEG has no complete end marker')
