// A 6510 with 64k of RAM and one or two SIDs, just enough of a C64 to run src/player.acme for tools/sidemu.py.
//
// The SIDs are reSID's.  There is no VIC and no CIA: the caller calls the play routine once per frame, and every write
// reaches the SID in the cycle it would on the real thing, counted from the start of the frame.
// Only the official opcodes are there, which is all the player uses; anything else stops with an error.
#include "sid.h"

#include <cstdint>
#include <cstring>

namespace {

constexpr int FRAME_CYCLES = 312 * 63;          // PAL
constexpr double CLOCK = 985248.0;
constexpr int MAX_CALL = 2000000;               // cycles after which a call is taken for an endless loop

struct Machine {
    uint8_t ram[0x10000];
    uint8_t regs[2][0x20];                      // what was last written to each SID
    reSID::SID* sid[2];
    int sids;
    uint16_t sid2;
    // the CPU
    uint8_t a, x, y, sp, p;
    uint16_t pc;
    int cycles;                                 // of this call
    int error;                                  // 0, or the address of a bad opcode, or -1 for a call without end
    // sound
    int clocked[2];                             // how far into the frame each SID is
    short* out[2];
    int got[2], room;
    int muted;                                  // no sound wanted: memory and regs only
};

enum { C = 1, Z = 2, I = 4, D = 8, B = 16, U = 32, V = 64, N = 128 };

void run_sid(Machine& m, int s, int until) {
    reSID::cycle_count delta = until - m.clocked[s];
    while (delta > 0 && m.got[s] < m.room)
        m.got[s] += m.sid[s]->clock(delta, m.out[s] + m.got[s], m.room - m.got[s]);
    m.clocked[s] = until;
}

bool io(const Machine& m) { return (m.ram[1] & 3) != 0 && (m.ram[1] & 4) != 0; }

uint8_t rd(Machine& m, uint16_t at) {
    return (at & 0xf000) == 0xd000 && io(m) ? 0 : m.ram[at];
}

void wr(Machine& m, uint16_t at, uint8_t v) {
    if ((at & 0xf000) != 0xd000 || !io(m)) {
        m.ram[at] = v;
        return;
    }
    for (int s = 0; s < m.sids; ++s) {
        uint16_t base = s ? m.sid2 : 0xd400;
        if (at >= base && at < base + 0x20) {
            if (!m.muted) {
                run_sid(m, s, m.cycles);
                m.sid[s]->write(at - base, v);
            }
            m.regs[s][at - base] = v;
        }
    }
}

uint16_t rd16(Machine& m, uint16_t at) { return rd(m, at) | rd(m, at + 1) << 8; }
void nz(Machine& m, uint8_t v) { m.p = (m.p & ~(N | Z)) | (v & N) | (v ? 0 : Z); }
void flag(Machine& m, int f, bool on) { m.p = on ? m.p | f : m.p & ~f; }
void push(Machine& m, uint8_t v) { m.ram[0x100 | m.sp--] = v; }
uint8_t pop(Machine& m) { return m.ram[0x100 | ++m.sp]; }

void adc(Machine& m, uint8_t v) {               // no decimal mode, the player never sets it
    int r = m.a + v + (m.p & C);
    flag(m, C, r > 0xff);
    flag(m, V, ~(m.a ^ v) & (m.a ^ r) & 0x80);
    nz(m, m.a = r);
}

void cmp(Machine& m, uint8_t reg, uint8_t v) {
    flag(m, C, reg >= v);
    nz(m, reg - v);
}

enum Mode { IMP, IMM, ZP, ZPX, ZPY, ABS, ABX, ABY, INX, INY };

// The address of the operand; `read` adds the cycle that crossing a page costs a read.
uint16_t operand(Machine& m, Mode mode, bool read) {
    uint16_t base, at;
    switch (mode) {
    case IMM: return m.pc++;
    case ZP:  return rd(m, m.pc++);
    case ZPX: m.cycles += 1; return uint8_t(rd(m, m.pc++) + m.x);
    case ZPY: m.cycles += 1; return uint8_t(rd(m, m.pc++) + m.y);
    case ABS: m.cycles += 1; at = rd16(m, m.pc); m.pc += 2; return at;
    case ABX:
    case ABY:
        base = rd16(m, m.pc);
        m.pc += 2;
        at = base + (mode == ABX ? m.x : m.y);
        m.cycles += 1 + (!read || (base ^ at) & 0xff00 ? 1 : 0);
        return at;
    case INX:
        base = uint8_t(rd(m, m.pc++) + m.x);
        m.cycles += 3;
        return m.ram[base] | m.ram[uint8_t(base + 1)] << 8;
    case INY:
        base = rd(m, m.pc++);
        base = m.ram[base] | m.ram[uint8_t(base + 1)] << 8;
        at = base + m.y;
        m.cycles += 2 + (!read || (base ^ at) & 0xff00 ? 1 : 0);
        return at;
    default: return 0;
    }
}

void branch(Machine& m, bool taken) {
    int8_t by = rd(m, m.pc++);
    if (taken) {
        uint16_t to = m.pc + by;
        m.cycles += (to ^ m.pc) & 0xff00 ? 2 : 1;
        m.pc = to;
    }
}

bool step(Machine& m) {
    uint16_t at = m.pc;
    uint8_t op = rd(m, m.pc++), v;
    m.cycles += 2;

    // the regular part of the opcode table: cc = 01 is ALU, cc = 10 shifts and the like
    static const Mode ALU[8] = {INX, ZP, IMM, ABS, INY, ZPX, ABY, ABX};
    if ((op & 3) == 1 && op != 0x89) {
        int what = op >> 5;
        uint16_t ea = operand(m, ALU[op >> 2 & 7], what != 4);
        // the access itself happens in the instruction's last cycle
        if (what == 4) {
            m.cycles += 1;
            wr(m, ea, m.a);
            return true;
        }
        v = rd(m, ea);
        if ((op >> 2 & 7) != 2) m.cycles += 1;
        switch (what) {
        case 0: nz(m, m.a |= v); break;
        case 1: nz(m, m.a &= v); break;
        case 2: nz(m, m.a ^= v); break;
        case 3: adc(m, v); break;
        case 5: nz(m, m.a = v); break;
        case 6: cmp(m, m.a, v); break;
        case 7: adc(m, ~v); break;
        }
        return true;
    }

    auto load = [&](uint8_t& reg, Mode mode) {
        uint16_t ea = operand(m, mode, true);
        if (mode != IMM) m.cycles += 1;
        nz(m, reg = rd(m, ea));
    };
    auto store = [&](uint8_t reg, Mode mode) {
        uint16_t ea = operand(m, mode, false);
        m.cycles += 1;
        wr(m, ea, reg);
    };
    auto compare = [&](uint8_t reg, Mode mode) {
        uint16_t ea = operand(m, mode, true);
        if (mode != IMM) m.cycles += 1;
        cmp(m, reg, rd(m, ea));
    };
    auto modify = [&](int what, Mode mode) {
        uint16_t ea = mode == IMP ? 0 : operand(m, mode, false);
        uint8_t w = mode == IMP ? m.a : rd(m, ea);
        bool carry = m.p & C;
        switch (what) {
        case 0: flag(m, C, w & 0x80); w <<= 1; break;
        case 1: flag(m, C, w & 0x80); w = w << 1 | carry; break;
        case 2: flag(m, C, w & 1); w >>= 1; break;
        case 3: flag(m, C, w & 1); w = w >> 1 | carry << 7; break;
        case 6: --w; break;
        case 7: ++w; break;
        }
        nz(m, w);
        if (mode == IMP) {
            m.a = w;
        } else {
            m.cycles += 3;
            wr(m, ea, w);
        }
    };
    static const Mode RMW[8] = {IMP, ZP, IMP, ABS, IMP, ZPX, IMP, ABX};

    switch (op) {
    case 0x06: case 0x0a: case 0x0e: case 0x16: case 0x1e:
    case 0x26: case 0x2a: case 0x2e: case 0x36: case 0x3e:
    case 0x46: case 0x4a: case 0x4e: case 0x56: case 0x5e:
    case 0x66: case 0x6a: case 0x6e: case 0x76: case 0x7e:
    case 0xc6: case 0xce: case 0xd6: case 0xde:
    case 0xe6: case 0xee: case 0xf6: case 0xfe:
        modify(op >> 5, RMW[op >> 2 & 7]); break;
    case 0xa2: load(m.x, IMM); break;  case 0xa6: load(m.x, ZP); break;  case 0xb6: load(m.x, ZPY); break;
    case 0xae: load(m.x, ABS); break;  case 0xbe: load(m.x, ABY); break;
    case 0xa0: load(m.y, IMM); break;  case 0xa4: load(m.y, ZP); break;  case 0xb4: load(m.y, ZPX); break;
    case 0xac: load(m.y, ABS); break;  case 0xbc: load(m.y, ABX); break;
    case 0x86: store(m.x, ZP); break;  case 0x96: store(m.x, ZPY); break;  case 0x8e: store(m.x, ABS); break;
    case 0x84: store(m.y, ZP); break;  case 0x94: store(m.y, ZPX); break;  case 0x8c: store(m.y, ABS); break;
    case 0xe0: compare(m.x, IMM); break;  case 0xe4: compare(m.x, ZP); break;  case 0xec: compare(m.x, ABS); break;
    case 0xc0: compare(m.y, IMM); break;  case 0xc4: compare(m.y, ZP); break;  case 0xcc: compare(m.y, ABS); break;
    case 0x24: case 0x2c:
        v = rd(m, operand(m, op == 0x24 ? ZP : ABS, true));
        m.cycles += 1;
        flag(m, Z, !(m.a & v));
        m.p = (m.p & ~(N | V)) | (v & (N | V));
        break;
    case 0xaa: nz(m, m.x = m.a); break;  case 0x8a: nz(m, m.a = m.x); break;
    case 0xa8: nz(m, m.y = m.a); break;  case 0x98: nz(m, m.a = m.y); break;
    case 0xba: nz(m, m.x = m.sp); break; case 0x9a: m.sp = m.x; break;
    case 0xca: nz(m, --m.x); break;      case 0xe8: nz(m, ++m.x); break;
    case 0x88: nz(m, --m.y); break;      case 0xc8: nz(m, ++m.y); break;
    case 0x18: flag(m, C, false); break; case 0x38: flag(m, C, true); break;
    case 0x58: flag(m, I, false); break; case 0x78: flag(m, I, true); break;
    case 0xb8: flag(m, V, false); break; case 0xd8: flag(m, D, false); break;
    case 0xea: break;
    case 0x48: m.cycles += 1; push(m, m.a); break;
    case 0x08: m.cycles += 1; push(m, m.p | B | U); break;
    case 0x68: m.cycles += 2; nz(m, m.a = pop(m)); break;
    case 0x28: m.cycles += 2; m.p = pop(m); break;
    case 0x10: branch(m, !(m.p & N)); break;  case 0x30: branch(m, m.p & N); break;
    case 0x50: branch(m, !(m.p & V)); break;  case 0x70: branch(m, m.p & V); break;
    case 0x90: branch(m, !(m.p & C)); break;  case 0xb0: branch(m, m.p & C); break;
    case 0xd0: branch(m, !(m.p & Z)); break;  case 0xf0: branch(m, m.p & Z); break;
    case 0x4c: m.cycles += 1; m.pc = rd16(m, m.pc); break;
    case 0x6c: m.cycles += 3; m.pc = rd16(m, rd16(m, m.pc)); break;
    case 0x20:
        m.cycles += 4;
        push(m, (m.pc + 1) >> 8);
        push(m, m.pc + 1);
        m.pc = rd16(m, m.pc);
        break;
    case 0x60:
        m.cycles += 4;
        m.pc = pop(m);
        m.pc = (m.pc | pop(m) << 8) + 1;
        break;
    default:
        m.error = at;
        return false;
    }
    return true;
}

int call(Machine& m, int pc, int a) {
    m.a = a;
    m.x = m.y = 0;
    m.p = I | U;
    m.sp = 0xfd;
    m.cycles = 0;
    m.error = 0;
    push(m, 0xff);                              // returns to $0000, where nothing ever is
    push(m, 0xff);
    m.pc = pc;
    while (m.pc != 0) {
        if (!step(m)) return -1;
        if (m.cycles > MAX_CALL) {
            m.error = -1;
            return -1;
        }
    }
    return m.cycles;
}

} // namespace

extern "C" {

Machine* machine_new() {
    Machine* m = new Machine;
    memset(m, 0, sizeof *m);
    m->ram[1] = 0x35;
    m->sids = 1;
    for (auto& s : m->sid) s = new reSID::SID;
    return m;
}

void machine_free(Machine* m) {
    for (auto& s : m->sid) delete s;
    delete m;
}

// model is 6581 or 8580.  False if reSID cannot do the sample rate.
int machine_setup(Machine* m, int sids, int sid2, int model, double rate) {
    m->sids = sids;
    m->sid2 = sid2;
    bool ok = true;
    for (auto& s : m->sid) {
        s->set_chip_model(model == 8580 ? reSID::MOS8580 : reSID::MOS6581);
        ok &= s->set_sampling_parameters(CLOCK, reSID::SAMPLE_RESAMPLE, rate);
        // reSID gives only the first SID of a process its 8580 filter's gate voltage and its 6581 filter's bias, the others
        // have what was in memory; this sets both
        s->adjust_filter_bias(0);
        s->reset();
    }
    return ok;
}

void machine_reset_sids(Machine* m) {
    for (auto& s : m->sid) s->reset();
}

void machine_voices(Machine* m, int mask) {     // bit 0-2: first SID, 3-5: second
    m->sid[0]->set_voice_mask(8 | (mask & 7));
    m->sid[1]->set_voice_mask(8 | (mask >> 3 & 7));
}

uint8_t* machine_ram(Machine* m) { return m->ram; }
uint8_t* machine_regs(Machine* m) { return m->regs[0]; }
int machine_error(Machine* m) { return m->error; }

// Call a routine without a sound.  The cycles it took, or -1.
int machine_call(Machine* m, int pc, int a) {
    m->muted = 1;
    return call(*m, pc, a);
}

// Call the play routine until ram[at[i]] == want[i] for all i, at most `frames` times.  The calls made, or -1.
int machine_seek(Machine* m, int pc, const uint16_t* at, const uint8_t* want, int n, int frames) {
    m->muted = 1;
    for (int f = 1; f <= frames; ++f) {
        if (call(*m, pc, 0) < 0) return -1;
        int i = 0;
        while (i < n && m->ram[at[i]] == want[i]) ++i;
        if (i == n) return f;
    }
    return -1;
}

// A frame with sound: both SIDs' samples to left and right, `room` at most.  Returns how many, or -1; *cycles is what
// the call took.
int machine_frame(Machine* m, int pc, short* left, short* right, int room, int* cycles) {
    m->muted = 0;
    m->out[0] = left;
    m->out[1] = right;
    m->room = room;
    m->got[0] = m->got[1] = m->clocked[0] = m->clocked[1] = 0;
    int took = pc ? call(*m, pc, 0) : 0;
    if (took < 0) return -1;
    *cycles = took;
    for (int s = 0; s < m->sids; ++s) run_sid(*m, s, FRAME_CYCLES);
    return m->got[0];
}

// The envelopes of all six voices, 0-255, for the level meters.
void machine_levels(Machine* m, uint8_t* out) {
    for (int s = 0; s < 2; ++s) {
        reSID::SID::State state = m->sid[s]->read_state();
        for (int v = 0; v < 3; ++v) out[3 * s + v] = state.envelope_counter[v];
    }
}

}
