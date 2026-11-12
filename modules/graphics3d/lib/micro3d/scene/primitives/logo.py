# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""scene.primitives.logo — стандартный объект «Логотип VBD» (АРХ_ЛОГОТИП.md).

Буквы VBD с фаской и две рамки — экспорт Дмитрия из 3ds Max, встроенный в код (zlib + base85, как
чайник). Данные — n-угольники Макса с масками сглаживания; триангулирует ядро (`PolyMesh`, ear_clip
для невыпуклых граней букв). Единственный генератор данных — `tools/gen_logo.py`.
"""
import math
import array as _array
import base64 as _b64
import struct as _struct
import zlib as _zlib

from ...core.colorspace import (srgb_to_linear)
from ...core.errors import (MalformedError)
from ...materials.material import (StandardMaterial)
from ...mesh.geometry import (PolyMesh)
from .base import (GeneratedObject)

_LOGO_B85 = (
    "c-m!}3Aj$x7smJZefM71JkMh?lQD!S`Wr*akjl&zNybD)$&?hzB~wBYLI{~6bGeZQV~NUGlzF`0x"
    "Bu%s>)qFWs^@th>-)9OKIg3Uu6_17+!r<`ch#sJTs^bdzB|>{nHRM?PGvGVho;(m*YBjo^(v>PjX"
    "B!;cEDrJLuU7y+X1hX6f&cmDL?jE$ZT$^JlBS>`K`S2>McU%kK?xjUPZ<~{Nc^C`HLjoOq)OJ>Fa"
    "6y%{DjEc%yE&0zTtX#B80V^PHO(G0XDZN#hfa-%jJWm!<z?OuH8s<N6Wf`f<&Oam~0+#JEmen;Vb"
    "oaWSp|G0uhax)?b`jO#?MT#P&*MjmjFj^n;ujC(<hYsU4vc=an`gL|2j95Ulm!Up#kKQ&~|@76ef"
    ">yVi<RL9io5He>rDPNN-WS;J)Jf(EVv|OUR#!+L=byi;chB42)t9;=CW6D3OeAOOf&JR?6c#tvSs"
    "><8Xm-sQ||1>t{`CQ5?j4)<iDdipRG3L_cP{6BnGN$|OP{6JHmuH{yqz1;!+N1pXAJ!iISoxlE#w"
    "?t!{NcUUmUu;Z=e)+0N>cvzMr(g)sr=qVW6I`IUi6%`lS?YE9<%nDkCZnkYRvRkm6twZZNWRr>-="
    "u*z@5s6FSIsSJ-z-MQ>{(Dqr6BjYv1gn{N)F&{iT@R@8F`=CX7|S=jWKMSyTD(y)j#NlJX;cVs>d"
    "g<#h+e?4d_Ef4iuy5!3m<8WXj#XY_g={4~|Bdr<j(H&X3S#u(@S=xv+k|1US(?ajU!V*larq2ut+"
    "-0y7~&%NKK@%L-%{Npb~O!50oaNhKDB4)^k$`gKzm^1Gx@AY29d>&JNE+t|*pHm+9TEsl_B=fmEV"
    "v=j=^_S}rG2Is_zdTO(NaZCPM9jcT%D1<Vm=0T&U(FXWQ>tiwHWZ7PVK<fUJsUPNpH*Jxgygc6=J"
    "VXju*on*`Ly@LrUiZ5ba2?LU8THf<FKjPQ+eLX^5;(F^Dc%=n<2{IIHf&>UUNN#7(InPLX18_?;u"
    "9+pkEN9U(h3ngC2QIWAp`j0Wo?3{znY|!}EyYdH5VLd=76ThPUBo#PBmbj2Iq<ZxO?{@G4?>75+p"
    "Ff5MZ9;Ys)qF?<N`1>@VP-w?xZ@R(cE;GciT@C^LpVt58IJOiH~hEL#)V7*FFKLppgTs?po9zflL"
    "wXVI^8Zl~(`Uc}qXiX8Lrl=!g)Dg8qjM`y6M2z(i>l<RMZ&<q!W9`Dagc$1*)*QrGbFiKu#(ILaB"
    "3S2Tt-$(#80!Pp1jJYql9_X?1L%Fk=za7%V)Xk`)&f0_zDA6`MlT~qFQb3mI*;D`cZ_~SuOUXSp^"
    "p%wkI*BC(Ie;!#ORB`^cZ@f1@9gHhvyN)^YA%h_<UCj?WuyvF?&6#z5K<Lm|b~C<KpXM_Ea++^YZ"
    "qX?RQOislzebsDbhtf5+^izmyle9J7B_Q{FC@wc~$PzB|#{cEyxes9|mWeagQsWNrFH<q2(M9onG"
    "0Uqx#pf9ZO1y05h#%vT<*YwbJVDBn2B+EHVb*M8L6%O5EpB>tb2r2JZ2Yb(C2Jkv+ku6juMm5wrJ"
    "bLC5xTKh_F<>$LuJEx%X{;RBAeM;BKWj(AdcShIAj;pPWHM`4O-iiH(r=E<a@#a&bHs!)yUg{s4#"
    ")p*C^JYF1wf!pVdB?mTwe>nEKXN{57xq?OaZc237_I!)wWvKXQ+dP1QM=@0<+DODdvb^JqU)k|(i"
    "Y|KWr^7}XO(B!Bm4*DSqsH%(*(_bmg7<T`U%#tT+HS#qCC@$sNMFb^7vXY`$1*pH?qg<jLXW`HH+"
    "CJb(J5i6tgRCD&N~hywphf*~embeyZ{X!(uknoIV+#-h(Hd_YlK-@Ec<I4IV=bkHJ@n;VXCvF}wu"
    "-AclY78N~1me1aH0fj1Dt8}I{S_yHb33=g30h*4kE^xrY+h?=?>bwrFhqISU=dtU2>81+Jp5Tiz@"
    "3u4p-wLpwoApgNVO8$}a;2Bg)^NbjIMs9<C@1prcjC`V(gJYAmH-l%>-`bCe(U0iCU=6IHeHX0NZ"
    "M4@Aqu0<!h|x#r9mMDz_!%*L?qYZt{zMFa!h6AUO1uZZA%@@Ju^<+Y!B@eY;wyLwF}wu-AclY7jo"
    "_Na8~fklK4Esqd|O-h38QC*%)Tlbk3APM%U{zmccLNFyMXc(S(~5ir2Na~Vbh0e*P<q2v%i$`<Tt"
    "}+`bOpJ<(V_)u=dEu@|=0Cr}ERUhRvCQ%Kw&qL5(Zg%PU5Q&FO2}%Uym78`t~buJ?W3MSSY`3V8<"
    "gIe(WQzF^aMYDqnB|NRn|*Ylox-I(l8DQ|tym~BbQr;IbE+BoHBk4rpD`O^1{$+3dHcHWp{DasGb"
    "lX-qr{-g9+^Bc;SuQsOKMdi0Mh0MspnxATN+=O(R&m~1e=8<~JyPq=Vcz)$a#9y7BQvP5hWU`h~Z"
    "sfUf;05k!ON30@s><7U3z;q>luv6KGM_!5eBf|-j*nB`V}RBg9&oirj9R0<!SlVC))X;niaH`j9Z"
    "|c$&#!8|5Th=xfBhKwM=e~8{3AyGk#oezIr5Acc}8x7zB{k^M2vhQhlr6w<P9<MhFk?}LN(0~V&n"
    "%oL5!Rr4~UTmcpfo44{sxex8Y~R@H0G&7#@ai5yQ9eDq?um^(lPlVt8yD*Fg9O-arg*pzerKchnj"
    "&YK{5^`@@LVG}zCS&^iWtv!+@*#Hd~T{KTM+9c8bZaw##WZ=&p1>mJoOOL}XkOwci}=d*U>Waasb"
    "#B8M|%JbBZ+52)RZ`(a;_Z&*6@29im+1fc>z`Oq{@6)xEuPzz2rAH*_zG8B!t=Tsr;B}6t+9pHd)"
    "83mV4~#eN{it=vNE(kUi~NUUf9p8*V^5WiPvcoi#i#Lh?<>C{d*Ea5D(@}tO>IJYJ>UHvF`r&jes"
    ")U49O|w-ygy<FJg(Q7^hU(|wOM)5wGlJtW937ii<q)G^?s*KjhF?Om9J|aF{8UEul9n(4`?1rmW`"
    "NA3zau}IAXfJq&$O(n4eB5&yy))l0H+u>ie*HsIcbwqQnzUC@(fAY)ZCJUPkudy)$ZEE+vJ{^Fx$"
    "B(JE}FRaU;GY}nMCp}c4Mu*uU(`FQEs^=p*h*c>v&o>Tsoyx+I|R(T!q%;gcvZ*>frLdTT%mFLxj"
    "iOLV>2$|Vul|R4Nn2s}eUU}xc_>c0@LybB5q4I`<)qC)y^Iq@_O0Rwk-sy^{#}LC~@KxY>@fExj>"
    "?<a#f82Wzyz%cCet<Vz3_k?VwF~M2#P9&>ju>@Et%GOfTCH!;M^m+?K@Yy5bwrFhqIQT;JJbs?>V"
    "+C1MvYJx#Hb5uff%(w{)6k;tT_+ftp;eG5hKsYEn?&r`3%-x$tQX_c<xItqh}GLXVIs@^+=zhH-r"
    "6^^d|ZdG5Qfb7@X_4_LqCdaWQ%aeG#myQ`FnRKBu|*7BPGaPa=jV;Wxza8$1*2uf#J=7N~D`Rx_q"
    "U8})fyMe#{qjpvUFnZsRm%&|{GW<Y=KwOR76c5tTl)J}O<zSdBCdDzIX+0{~ewyfki`9fS8Klwr2"
    "e>nDmj$>bxqgQ+y-`P7pji1}Be8t(Qt*}dZ-5F8)W(K{UC$2<o*#de!nLdu%qRo|ei;LOqNy^vC{"
    "_4ai<$n~6*<y>87djBNy+2ppp?1vnJ*m9d9a$THQC<^!^1Pad?Xu6zWR>5V7_%1}C|}bfW@i`Dyz"
    "TosW-Iqp{^{bF?SH@Wlq}XhKT`SPTQM7Hr2GNdKYx>~e5&lRe{H2a;|^<k&sE-fv$d!ZYUgT%7&S"
    "s&f_-v5tp#G_9C`kCjNBs6E=F#HXWUuMXV42*G>3?hL*xxH@`hXm-()0L$PZ%V2RR9RHBs|`7<s_"
    "G2YU~>cib;x+%N7CG42sQL<}FoZ^1WY@f$oA@UiME#PAP1^Y0iwfd_(pvUmV>M~u3o)`(GS)Hmo0"
    "sqaeW5H&>|gYQ&5w04M5JJba+>e8g6)IV2d^GV)YcGriO?G}mWOI)P&6}wa7+k0-=e->vlTP3y<|"
    "M7Arvlex{ean`A<BHvYXS&4IBwm}6(PX==V^&FwG28oJw#y}+d-kSn{dVSn&yskf@Kti`baKoIzF"
    "n?ivz%*n<#eW?T*EGjI}A@SWo7<NGNxtA1XDxebuv!_iFe67OC??<Yxa7HSIC&n61SH7+91cSmw8"
    "g<`u9lORpvP_*Y*|qOO8Dx@g_O8uEdSy8Wu^sOpfg!@lqMHRpRK-j6r?|FS~8CjlLS>r=P^VYF-Q"
    "Sv%AY3yI^OAAV1$qJY!mh;9d?-x?_j*ycXo=fW#vtMt+V>(lN*b#$;)GHONoj5w~snMHvI$OX39K"
    "$WIbE<^<0o*MR(-nHg_-$~7QAlg`L`Bl9CaBiF^5krE?6gC))`^B_Mbzlk?-5+gsCBu+mpW00ToG"
    "S5o6e&i=v=9wqghWw0{W8an-`RONd>L(e4{2Z5Kv&;1$KUXD=7-QtIVIG!0<Ba|%KTTK^;g2}RVU"
    "CFxz3#>MGeMNj8=sCWQIy^rpPnp(D5Ez%BbmH$n9Sbz%w$<aS-tUD$+C&Ed*ic{g}i%-<DWT1Ilc"
    "RcV+@wd`|bW8SZ>}&oOhpKd3Yagd?Hz1-iI5Xfh-^I!;Q~GmY?_G#%Ccb!259HvytU+_ZHST2YEq"
    "JAyHvb5m8apRdf&kUjfdWkJpoj_mPYDkNMIwe}?srXC2eCKABw&!piUAIg0X}g?SA)pYv03(Y>M)"
    "B6%e<Uy+w2D<vxJ)vq*J8Btk}mnADFD(~^~WEDjBdHg;yc`TVq9<M}JSyaX2RmiG}s(HK`+5MvG9"
    "<NSTLsZk_HOU?j)$({Pvf83Lo{#I0Jt(T{@w#O7L=SoVAu{B*zQ^m6H4r`G@khx1Cu->NhGdOIjX"
    "mC&tcj?p$D5Kh6FutjN6DItT6p){f~=+JF>m~1WUWMxd*dG`dqULO8{e9&ji{~1+mf{tJ?Zf$$=Z"
    "va^7vC^Pm7-M_%mc3L>)cek*t%bv&TD=brE&-cvrG+qV68=PS!(|<nbi3o}y<x{w!H9QE$|gyf@j"
    "s>?yad;rDZ*KJ2Fmc?q)T*-vgADMi+o{p5HVvKQD-j+Z0r$9{6W0$G3dlj9Z12C$zTuS_<O{p5I6"
    "vO(-8$L}W_%zkpb2HA`3C&wQk8^V5a>uGJWm)K8^KS(x|{p5H(vSHpD7RMOuW%iTf4ai<$KRNzCv"
    "RBzpjyED3&VF*d3E2qtljF_EUSmJG`)yA4I{V3uZ%H<i{p7~CB71}V<i<ZiHj4e^cpI|O>?g<Dk&"
    "R(LIo_UZEc?mvr^&{#pB(Q%_9pwu@lIsp*-wslA$yDc<ajr-3G64wdyu`&esa7g**okfw}0tH_8f"
    "Z(iF=s8!6%9)i6)EQ6}=~#B1#rb6-^VpFPbizA(|<gC7LbzKr~16p=hpXo@l=4BhdoU$D)OzPk5e"
    "pc#RWyZ{wMham?iy)?gHCH<C4fjb0f}kG(=~4x^`EVlTYN9vZ~n8^E6J$6oKtHKLE#1B*n9MN34V"
    "de8As$(D+idF%NyvgM-BJpLKk3eifBuOwR~`rPB6ldTr5@%S3DwW2RP{sq}O(Rz=sC)*&}=<$tYn"
    "?zrF{7bUUqAecZLWcX_>aE*b$+n5Md*ip0?GWws#_uHCCED$c-%a+l=o^oJL$*hh;_(!+Z$*1OzL"
    "#vD=sS;pN48(|y~n>N`$6=h$A2Wlzb820@dIQBMTb0oi0rWFh{unR9TolT@t?_l5gqe<b&PB=z2}"
    "~H`2DNsIDO}ycT31l(06X#TT1pDedqXcvft@D$5)X3LEkyPitHqP=lE)}Q}mtVYspU2caE<kJ44?"
    "&zJcs4edqWlvUBvE<D1F;^l}!*80;_l&W+zjcAma-<9Co<pzqxHU1WdLcaDEe_78pM_#U#0^qu41"
    "l3k+j9N$NFnZ9#;KiL)f&ha0}uF`jo|3r3;zH|H_*>(EP@xx>{=sU-clHH{5oUeW%`<33q0hRb0{"
    "Fdmp=#D5=6cxopmc1Slg+&qcy(nIkAWA1n6r~qs2<bdGc@5Wj?N@ovmzk@J%<<o>&3V@JPkP}jJ#"
    "?DhJ4w&}POqO}kGM5GqntOBD6=R_=&p~lkYyER3*GJ2Y-HI*IXs?&ET<@!$8(Y87Ul7H9<scme4)"
    "E*Vm`9`q5|Id0%Qe6g}m{F$O?;!c;kzZ6%FaP4abX--6JaQ@#19nib{CA1X)Q@DUX*TD=jMH@iJs"
    "(MddtRj;y?>g2yY6-6yK(@rq=XM3p^WnXHPas>iF6RTJIs)$x8Z)EKpPYbbtK7u8^$o!2vy)nuJr"
    "Z)7EVfOU2}J6SE(+3}oYwOMD!bCcC!o!uIgm+V2-*^SRnR+n{l;|r42W1Zdj!ekGz&W;x)dzf{0{"
    "2sFUth3|yk~LtR9WP1t2<z;4X|n&Z&W@KQYsfk~UY@KG>+JY_WQ|#8$19OFVVxbXLe`XZc6F>qR-"
    "LuS0r;*`oxGXoQBiYI3sFnaW1?1~$3;(wT8r9<+KSqVo)ongJ;mdj^4yJi%?)|4k1$8|ncIh0le("
    ";B9eSV^y;GB(!!@?&dv0-lA1cl7KIQp6rxL%@RO9!Tn*6R(hrL>g{aB8DR+0Tvm3@(s>s&UjU%9w"
    "0<>Pu&i0eo(t`C^A4)=~5xhLGhz20{2;dXOxmcl*Pcic<;$UV{_?tOmdo@NpE%*(hJUdcV~8tz@!"
    "^M2~`TTgv{!)eHGGfnx;r3JsGJkD<<ZTaovDSp%F$Zr*0`3)k;eP`f%4eC6H?<TYPt}>JFF4OrgG"
    "mY;y$$XYsKHH*v*4^Q=56`X)e3m8h*_Oa(T^yf%VLl5nPcq+~-s8K}WWHNX<U7zpz7s9rJJNi<Gt"
    "K2Y)Er)aEBdx2ecYVBZbqNBr*GTQ$8G5AC%o_7PfPrasDr4Zw{~_U>m=&zt+k!Wx`?`ZyenBZQFo"
    "7bC+i_f@^}(iPtmj9GwoTjUZURK_}*mCiTZfs`;a{^>g$c~OZI}OpU3-=^%o8B_yDqjqCp-XL^fF"
    "TqQ_q(8zOqi<1dj76%F(FFtV3LuXy|wvR6gJJwBXlgy=Pozee`DXr#wSlD#1s<?&HuqeWvpK89?p"
    "Xq?B#k-aGz@A2_uZ;2*&d;;0qqIW$04%tM}B+plq$l$rBy=O9hPZqsP-?_EC1KE4@om=}mkxilR9"
    "PdJwOy4=)jch7?=XejYY4ly%cM`Jq={q;R7uj_B&W(SLYzBSj#y?LslfHBO1+rQ6o#Xw<X47|$4<"
    "!45zH@vq*&O=L@gZa%(szyzC7Vm%IsP))Jo?V@SIOqncaD!B`-r}C{B^Pg^qu2xkbO+wIX;?fA${"
    "lgSh7#(JICK7TSVVE{ubF{`p)sU$(GP}&Q}x3Cew>J0MFUU<e!R`ik69%i#`*r5Umug5`8XOEm|X"
    "5EBZpTj>j$GIT!I-7xEq#FgNp=)48n09M*6)Yd@2onNF`wqeqkJ?f2LdZVg{A@dnXG(I&6gHj#ZP"
    "+U)h_X0k09>#e0<k!=-i^Tux@+b-JSjo(4GQ?$z)zl&_Q=xdLEP4<mwkH`0rrHH=u__t(xMf*Iyk"
    "L)|qevj`b`(E^e$A2LEQS_6?e<C{|I_U9(WQRnDJ${(%i0G)tkCOc?`o+utFJ!3AdT*`6?_;80Ss"
    "&-gjbz7JALrpO$xg67Zq3<3_8aTt#&0G2o%M0!x0C(B`nd5s$xgC9j_)Qr#rin@4cTed$MF=hGpv"
    "u}d&$nSK8}A!c8>LN{Cl!LSs%xLB>Ri?ar^+;dDh4ALu40NAIFc7{muHg{QpdLj5Wgn*oz+{|3`F"
    "DbV+nsbVYPkbWL<!bVGC#-!eqEMR!E0JnnCv^E|KhPu}BM=H@hWdXlyHoi#kc+W#85`|V{CpPe1K"
    "H|xqhR}%M9y}3u~%e~J4?rC1+US$~fAj7%0*vxfc8~b|~`*sieaUc8a2lmfF_Qg^9eLdHm&75x}_"
    "aI}qw;0bo!#lhO{9XAvu9<6@&x_1cD)V-mdA!NIUT2=KGVhmp+*+=|tGOnx;u^hzYxZ)k;Y+zT=k"
    "va$=9X*8Bg!kv7rx8$OI$!yP*f;<*Efa83gaHU@kPjrii&w0bKe6G@f@xXG55Wq5}eP?Uy!UM=X2"
    "u=la=B*-29lkw5SZvk@k0@5|<T~<9u%Z5@h8$pBrD2tOC#BIOfjH+?4UI2Xp6VZpwM{mm@2}`P}&"
    "OWW{)nu$Q0Q<V8K6kNGOV^CWurn}=gdc|0%g|6U#w_OAaPj`h!5ocB|f$0T}wD9y3OJYI%5$j@VZ"
    "4@D)2;oXqlPW$&ZIG-qjJb34hBa0U$c;geu(&4-w$K2`VcZRT@BkkYq$nT7zOq|cnA0f-k`P}$;v"
    "MfA@n;&y$6=mZ&9LL<*@o#K6U)sOhA<N16-1y97xp)r8F?W=?$>v=T<_<A8IlTFEkR@<FH$Ep>BF"
    "_=_@`L#kd0&nj<}1weBzpIYW76?D9mm)V%xT!02iKpTWBv1H;QeIhF^QfZvT|&q$1&FMT5!z&0Yh"
    "ZR8~"
)

#: части, как галочки Teapot: буквы, внутренняя рамка, внешняя рамка (по ней — масштаб)
LOGO_PARTS = ("letters", "inner_frame", "outer_frame")

#: координаты данных — целые ×10⁴ (OBJ Макса — 4 знака)
_Q = 10000.0


def _logo_data(h):
    """Распаковать данные: (вершины — плоский кортеж целых ×10⁴, {часть: [(маска, вершины)]})."""
    h.stress()
    raw = _zlib.decompress(_b64.b85decode("".join(_LOGO_B85)))
    h.stress_amount(len(raw) / 4096.0)
    nv = _struct.unpack_from("<I", raw, 0)[0]
    verts = _struct.unpack_from("<%di" % (3 * nv), raw, 4)
    off = 4 + 12 * nv
    nparts = _struct.unpack_from("<I", raw, off)[0]; off += 4
    parts = {}
    for name in LOGO_PARTS[:nparts]:
        nf = _struct.unpack_from("<I", raw, off)[0]; off += 4
        faces = []
        for _f in range(nf):
            sg, k = _struct.unpack_from("<II", raw, off); off += 8
            faces.append((sg, _struct.unpack_from("<%dI" % k, raw, off))); off += 4 * k
        parts[name] = faces
    return verts, parts


def logo_material():
    """Материал логотипа по умолчанию — золото из `.mtl` Дмитрия: Kd (0.933, 0.774, 0.374) — цвет
    Макса в sRGB → линейный; металл (Pm 1), шероховатость 0.27 (Pr)."""
    c = tuple(srgb_to_linear(x) for x in (0.933, 0.774, 0.374))
    return StandardMaterial("vbd_gold", base_color=c + (1.0,), metallic=1.0, roughness=0.27)


class Logo(GeneratedObject):
    """
    Логотип VBD (АРХ_ЛОГОТИП.md). `size` — ширина ВНЕШНЕЙ рамки по x (выключенная рамка масштаб
    не меняет, как тулово у чайника); дно — на y = 0, центр внешней рамки — в начале координат.
    Части — флагами. Грани — n-угольники Макса с его группами сглаживания (нормали — ядром по
    группам).
    """
    dimensions = ("size",)  # размеры-длины: отрицательный — GeometryWarning (АРХ_СЦЕНА_API §4)
    closed = True  # поверхность замкнута? — проверка сцены `OPEN` (ТЗ_MVP М2)
    persist = ("size", "letters", "inner_frame", "outer_frame")  # m3d: аргументы конструктора (АРХ_IO §2)
    __slots__ = ("size", "letters", "inner_frame", "outer_frame")
    type_name = "logo"
    upright = True                 # стоит по вертикали сцены (АРХ_ОСИ §4.1)

    def __init__(self, size=1.0, letters=True, inner_frame=True, outer_frame=True):
        super().__init__()
        self.size = size
        self.letters = bool(letters); self.inner_frame = bool(inner_frame)
        self.outer_frame = bool(outer_frame)

    def _build(self, h):
        size = self.size
        if not isinstance(size, (int, float)) or not math.isfinite(size) or size <= 0.0:
            raise MalformedError("Logo: size — a finite number > 0")
        on = [p for p in LOGO_PARTS if getattr(self, p)]
        if not on:
            raise MalformedError("Logo: enable at least one part")
        verts, parts = _logo_data(h)
        # масштаб и привязка — по внешней рамке (дно y = 0, центр рамки — в начале координат)
        ov = {v for _sg, f in parts["outer_frame"] for v in f}
        xs = [verts[3 * v] for v in ov]; zs = [verts[3 * v + 2] for v in ov]
        y0 = min(min(verts[3 * v + 1] for _sg, f in parts[p] for v in f) for p in LOGO_PARTS)
        cx = (min(xs) + max(xs)) / 2.0; cz = (min(zs) + max(zs)) / 2.0
        s = size / float(max(xs) - min(xs))
        used = sorted({v for p in on for _sg, f in parts[p] for v in f})
        remap = {v: i for i, v in enumerate(used)}
        nv = len(used)
        h.bits_cost(nv, 30)
        h.charge(nv * 3 * 4)
        pos = h.alloc_array("f", nv * 3)        # позиции мешей либы — float32
        for i, v in enumerate(used):
            pos[3 * i] = (verts[3 * v] - cx) * s
            pos[3 * i + 1] = (verts[3 * v + 1] - y0) * s
            pos[3 * i + 2] = (verts[3 * v + 2] - cz) * s
        # развёртка (АРХ_ЛОГОТИП §1): планарная сверху по габариту внешней рамки — u по +x, v к −z
        # (дальний край — v = 1, как у Plane); функция точки — непрерывна по любому ребру
        span = float(max(max(xs) - min(xs), max(zs) - min(zs)))
        u0 = min(xs); v0 = max(zs)
        faces = []
        sm = _array.array("I")
        uv = _array.array("f")
        for p in on:
            for sg, f in parts[p]:
                faces.append([remap[v] for v in f])
                sm.append(sg)
                for v in f:
                    uv.append((verts[3 * v] - u0) / span)
                    uv.append((v0 - verts[3 * v + 2]) / span)
        return PolyMesh.from_faces(h, pos, nv, faces, smoothing=sm, corners={"uv": (2, uv)})
