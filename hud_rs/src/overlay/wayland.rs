//! Pure-Rust Wayland `zwlr_layer_shell_v1` + `wl_shm` click-through overlay client.
//!
//! Connects directly to `WAYLAND_DISPLAY` over a Unix domain socket with zero
//! external Wayland C library dependencies. Uses `memfd_create` + `mmap` +
//! `SCM_RIGHTS` for a double-buffered reusable `wl_shm` ring so steady-state
//! frames perform zero FD creations or allocations.

use std::env;
use std::io::{Read, Write};
use std::mem;
use std::os::fd::AsRawFd;
use std::os::unix::net::UnixStream;
use std::path::PathBuf;
use std::ptr;

use super::{OverlayBackend, OverlayCanvas, OverlayPlacement};

const WL_DISPLAY_ID: u32 = 1;

// zwlr_layer_shell_v1 constants
const LAYER_OVERLAY: u32 = 3;
const ANCHOR_TOP: u32 = 1;
const ANCHOR_LEFT: u32 = 4;
const KEYBOARD_NONE: u32 = 0;
const SHM_FORMAT_ARGB8888: u32 = 0;

// Maximum time spent waiting for compositor events.
const ROUNDTRIP_TIMEOUT_MS: i32 = 500;
const CONFIGURE_ATTEMPTS: usize = 15;
const CONFIGURE_STEP_MS: i32 = 20;
const RELEASE_WAIT_ATTEMPTS: usize = 3;
const RELEASE_WAIT_STEP_MS: i32 = 5;

/// Metadata reported by a bound `wl_output` global.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct OutputInfo {
    pub global_name: u32,
    pub version: u32,
    pub obj_id: u32,
    pub x: i32,
    pub y: i32,
    pub width: i32,
    pub height: i32,
    pub scale: i32,
}

impl OutputInfo {
    pub fn new(global_name: u32, version: u32, obj_id: u32) -> Self {
        Self {
            global_name,
            version,
            obj_id,
            x: 0,
            y: 0,
            width: 0,
            height: 0,
            scale: 1,
        }
    }
}

/// Encode one Wayland string (u32 length including NUL terminator + 4-byte padding).
pub fn pack_string(text: Option<&str>) -> Vec<u8> {
    let Some(text) = text else {
        return 0u32.to_ne_bytes().to_vec();
    };
    let bytes = text.as_bytes();
    let len_with_nul = bytes.len() + 1;
    let padded = (len_with_nul + 3) & !3;
    let mut out = Vec::with_capacity(4 + padded);
    out.extend_from_slice(&(len_with_nul as u32).to_ne_bytes());
    out.extend_from_slice(bytes);
    out.push(0);
    out.resize(4 + padded, 0);
    out
}

/// Decode one Wayland string starting at `offset`, returning `(text, next_offset)`.
pub fn unpack_string(payload: &[u8], offset: usize) -> Result<(String, usize), String> {
    if offset.checked_add(4).is_none_or(|end| end > payload.len()) {
        return Err("truncated Wayland string length".to_owned());
    }
    let len_bytes: [u8; 4] = payload[offset..offset + 4]
        .try_into()
        .map_err(|_| "failed to read Wayland string length".to_owned())?;
    let length = u32::from_ne_bytes(len_bytes) as usize;
    let data_start = offset + 4;
    if length == 0 {
        return Ok((String::new(), data_start));
    }
    let padded = (length.checked_add(3).ok_or("Wayland string length overflow")?) & !3;
    let next_offset = data_start
        .checked_add(padded)
        .ok_or("Wayland string offset overflow")?;
    if next_offset > payload.len() {
        return Err("truncated Wayland string payload".to_owned());
    }
    let text_end = data_start + length - 1;
    let text = String::from_utf8_lossy(&payload[data_start..text_end]).into_owned();
    Ok((text, next_offset))
}

/// Encode one Wayland wire message (8-byte header + already-packed body).
pub fn encode_msg(obj_id: u32, opcode: u16, body: &[u8]) -> Vec<u8> {
    let size = 8usize + body.len();
    let size_op = ((size as u32) << 16) | u32::from(opcode);
    let mut out = Vec::with_capacity(size);
    out.extend_from_slice(&obj_id.to_ne_bytes());
    out.extend_from_slice(&size_op.to_ne_bytes());
    out.extend_from_slice(body);
    out
}

/// Pick the `wl_output` matching `(monitor_x, monitor_y)`.
///
/// Returns `(wl_output_id, out_x, out_y, scale)`. An `obj_id` of `0` lets the
/// compositor target its currently active output.
pub fn pick_output(
    outputs: &[OutputInfo],
    monitor_x: Option<i32>,
    monitor_y: Option<i32>,
) -> (u32, i32, i32, i32) {
    if let (Some(mx), Some(my)) = (monitor_x, monitor_y) {
        if let Some(out) = outputs.iter().find(|o| o.x == mx && o.y == my) {
            return (out.obj_id, out.x, out.y, out.scale.max(1));
        }
        // Fallback for Wayland Window capture where stream position is a window
        // coordinate inside an output rather than the output's top-left origin.
        if let Some(out) = outputs.iter().find(|o| {
            let scale = o.scale.max(1);
            let lw = (o.width / scale).max(1);
            let lh = (o.height / scale).max(1);
            o.width > 0 && o.height > 0 && mx >= o.x && mx < o.x + lw && my >= o.y && my < o.y + lh
        }) {
            return (out.obj_id, out.x, out.y, out.scale.max(1));
        }
    }
    (0, 0, 0, 1)
}

/// Pick the index of the first non-busy slot in a reusable buffer ring.
pub fn select_free_slot(busy_flags: &[bool]) -> Option<usize> {
    busy_flags.iter().position(|&busy| !busy)
}

fn push_u32(buf: &mut Vec<u8>, v: u32) {
    buf.extend_from_slice(&v.to_ne_bytes());
}

fn push_i32(buf: &mut Vec<u8>, v: i32) {
    buf.extend_from_slice(&v.to_ne_bytes());
}

fn read_u32(bytes: &[u8], offset: usize) -> Option<u32> {
    let slice = bytes.get(offset..offset + 4)?;
    Some(u32::from_ne_bytes(slice.try_into().ok()?))
}

fn read_i32(bytes: &[u8], offset: usize) -> Option<i32> {
    let slice = bytes.get(offset..offset + 4)?;
    Some(i32::from_ne_bytes(slice.try_into().ok()?))
}

struct MmapBuf {
    ptr: *mut u8,
    len: usize,
}

// Safety: each MmapBuf exclusively owns its client-side mapping and is accessed
// only through &mut self on WaylandOverlayBackend (never shared across threads).
unsafe impl Send for MmapBuf {}

impl MmapBuf {
    fn as_mut_slice(&mut self) -> &mut [u8] {
        // Safety: ptr was mapped with PROT_READ | PROT_WRITE for `len` bytes.
        unsafe { std::slice::from_raw_parts_mut(self.ptr, self.len) }
    }
}

impl Drop for MmapBuf {
    fn drop(&mut self) {
        if !self.ptr.is_null() && self.len > 0 {
            // Safety: ptr and len originate from a successful libc::mmap call.
            unsafe {
                libc::munmap(self.ptr as *mut libc::c_void, self.len);
            }
            self.ptr = ptr::null_mut();
            self.len = 0;
        }
    }
}

struct ShmSlot {
    mmap: MmapBuf,
    width: u32,
    height: u32,
    buffer_id: u32,
    busy: bool,
}

struct WaylandEvent {
    obj_id: u32,
    opcode: u16,
    body: Vec<u8>,
}

/// Minimal pure-Rust Wayland click-through overlay using `zwlr_layer_shell_v1`.
pub struct WaylandOverlayBackend {
    stream: Option<UnixStream>,
    rx: Vec<u8>,
    next_id: u32,
    globals: Vec<(String, u32, u32)>,
    outputs: Vec<OutputInfo>,
    compositor_id: u32,
    compositor_version: u32,
    shm_id: u32,
    layer_shell_id: u32,

    surface_id: u32,
    layer_surface_id: u32,
    slots: Vec<ShmSlot>,
    overflow_slots: Vec<ShmSlot>,
    configured: bool,
    bound_output_id: u32,
    last_geom: Option<(i32, i32, u32, u32, i32)>,
    last_buffer_scale: i32,
    hidden: bool,
    last_error: String,
}

impl WaylandOverlayBackend {
    /// Connect to `WAYLAND_DISPLAY` and bind `wl_compositor`, `wl_shm`,
    /// `zwlr_layer_shell_v1`, and all `wl_output` globals.
    pub fn connect() -> Result<Self, String> {
        let sock_path = resolve_wayland_socket_path()?;
        let stream = UnixStream::connect(&sock_path)
            .map_err(|e| format!("failed to connect to Wayland socket {}: {e}", sock_path.display()))?;

        let mut backend = Self {
            stream: Some(stream),
            rx: Vec::with_capacity(4096),
            next_id: 2,
            globals: Vec::new(),
            outputs: Vec::new(),
            compositor_id: 0,
            compositor_version: 0,
            shm_id: 0,
            layer_shell_id: 0,
            surface_id: 0,
            layer_surface_id: 0,
            slots: Vec::with_capacity(2),
            overflow_slots: Vec::new(),
            configured: false,
            bound_output_id: 0,
            last_geom: None,
            last_buffer_scale: 1,
            hidden: false,
            last_error: String::new(),
        };

        let reg_id = backend.alloc_id();
        backend.send(WL_DISPLAY_ID, 1, &reg_id.to_ne_bytes())?; // get_registry
        let cb_id = backend.alloc_id();
        backend.send(WL_DISPLAY_ID, 0, &cb_id.to_ne_bytes())?; // sync

        let mut output_globals: Vec<(u32, u32)> = Vec::new();
        let mut done = false;
        for _ in 0..20 {
            let events = backend.pump(50);
            for ev in events {
                if ev.obj_id == reg_id && ev.opcode == 0 && ev.body.len() >= 12 {
                    let Some(name) = read_u32(&ev.body, 0) else {
                        continue;
                    };
                    let Ok((iface, off)) = unpack_string(&ev.body, 4) else {
                        continue;
                    };
                    let Some(version) = read_u32(&ev.body, off) else {
                        continue;
                    };
                    if iface == "wl_output" {
                        output_globals.push((name, version));
                    } else {
                        backend.globals.push((iface, name, version));
                    }
                } else if ev.obj_id == cb_id && ev.opcode == 0 {
                    done = true;
                }
            }
            if done || backend.stream.is_none() {
                break;
            }
        }

        if !done {
            backend.close();
            return Err("timed out waiting for Wayland registry sync".to_owned());
        }

        let (comp_id, comp_ver) = backend.bind_global("wl_compositor", 4, reg_id)?;
        let (shm_id, _) = backend.bind_global("wl_shm", 1, reg_id)?;
        let (layer_id, _) = backend.bind_global("zwlr_layer_shell_v1", 4, reg_id)?;
        backend.compositor_id = comp_id;
        backend.compositor_version = comp_ver;
        backend.shm_id = shm_id;
        backend.layer_shell_id = layer_id;

        for (name, ver) in output_globals {
            let use_ver = ver.min(3);
            let oid = backend.alloc_id();
            let mut body = Vec::with_capacity(32);
            push_u32(&mut body, name);
            body.extend_from_slice(&pack_string(Some("wl_output")));
            push_u32(&mut body, use_ver);
            push_u32(&mut body, oid);
            backend.send(reg_id, 0, &body)?;
            backend.outputs.push(OutputInfo::new(name, use_ver, oid));
        }

        if !backend.roundtrip(ROUNDTRIP_TIMEOUT_MS) {
            let err = if backend.last_error.is_empty() {
                "Wayland initial output roundtrip failed".to_owned()
            } else {
                backend.last_error.clone()
            };
            backend.close();
            return Err(err);
        }

        if !backend.last_error.is_empty() {
            let err = backend.last_error.clone();
            backend.close();
            return Err(err);
        }

        Ok(backend)
    }

    fn alloc_id(&mut self) -> u32 {
        let id = self.next_id;
        self.next_id += 1;
        id
    }

    fn bind_global(&mut self, iface: &str, max_ver: u32, reg_id: u32) -> Result<(u32, u32), String> {
        let Some((_, name, ver)) = self
            .globals
            .iter()
            .find(|(g_iface, _, _)| g_iface == iface)
            .cloned()
        else {
            self.close();
            return Err(format!("Wayland compositor does not advertise {iface}"));
        };
        let use_ver = ver.min(max_ver);
        let oid = self.alloc_id();
        let mut body = Vec::with_capacity(16 + iface.len() + 4);
        push_u32(&mut body, name);
        body.extend_from_slice(&pack_string(Some(iface)));
        push_u32(&mut body, use_ver);
        push_u32(&mut body, oid);
        self.send(reg_id, 0, &body)?;
        Ok((oid, use_ver))
    }

    fn send(&mut self, obj_id: u32, opcode: u16, body: &[u8]) -> Result<(), String> {
        let Some(ref mut stream) = self.stream else {
            return Err("Wayland socket is closed".to_owned());
        };
        let msg = encode_msg(obj_id, opcode, body);
        if let Err(e) = stream.write_all(&msg) {
            self.last_error = format!("Wayland write failed: {e}");
            self.stream = None;
            return Err(self.last_error.clone());
        }
        Ok(())
    }

    fn send_with_fd(&mut self, obj_id: u32, opcode: u16, body: &[u8], fd: libc::c_int) -> Result<(), String> {
        let Some(ref stream) = self.stream else {
            return Err("Wayland socket is closed".to_owned());
        };
        let msg = encode_msg(obj_id, opcode, body);
        let sock_fd = stream.as_raw_fd();

        // Safety: iov points to `msg` for the duration of sendmsg, and cmsg_buf
        // is properly aligned for cmsghdr holding a single `c_int` FD.
        let sent = unsafe {
            let mut iov = libc::iovec {
                iov_base: msg.as_ptr() as *mut libc::c_void,
                iov_len: msg.len(),
            };
            let cmsg_space = libc::CMSG_SPACE(mem::size_of::<libc::c_int>() as u32) as usize;
            let mut cmsg_buf = vec![0u64; cmsg_space.div_ceil(mem::size_of::<u64>())];
            let mut hdr: libc::msghdr = mem::zeroed();
            hdr.msg_iov = &mut iov;
            hdr.msg_iovlen = 1;
            hdr.msg_control = cmsg_buf.as_mut_ptr() as *mut libc::c_void;
            hdr.msg_controllen = cmsg_space as _;

            let cmsg = libc::CMSG_FIRSTHDR(&hdr);
            if cmsg.is_null() {
                return Err("CMSG_FIRSTHDR returned null".to_owned());
            }
            (*cmsg).cmsg_level = libc::SOL_SOCKET;
            (*cmsg).cmsg_type = libc::SCM_RIGHTS;
            (*cmsg).cmsg_len = libc::CMSG_LEN(mem::size_of::<libc::c_int>() as u32) as _;
            ptr::copy_nonoverlapping(
                &fd as *const libc::c_int,
                libc::CMSG_DATA(cmsg) as *mut libc::c_int,
                1,
            );
            libc::sendmsg(sock_fd, &hdr, libc::MSG_NOSIGNAL)
        };

        if sent < 0 {
            let err = std::io::Error::last_os_error();
            self.last_error = format!("Wayland sendmsg failed: {err}");
            self.stream = None;
            return Err(self.last_error.clone());
        }
        if (sent as usize) < msg.len() {
            let rem = &msg[sent as usize..];
            if let Some(ref mut s) = self.stream {
                if let Err(e) = s.write_all(rem) {
                    self.last_error = format!("Wayland tail write failed: {e}");
                    self.stream = None;
                    return Err(self.last_error.clone());
                }
            }
        }
        Ok(())
    }

    fn pump(&mut self, timeout_ms: i32) -> Vec<WaylandEvent> {
        let mut events = Vec::new();
        let Some(ref mut stream) = self.stream else {
            return events;
        };

        let mut pfd = libc::pollfd {
            fd: stream.as_raw_fd(),
            events: libc::POLLIN,
            revents: 0,
        };
        // Safety: pfd points to a single initialized pollfd struct.
        let poll_rc = unsafe { libc::poll(&mut pfd, 1, timeout_ms) };
        if poll_rc > 0 && (pfd.revents & (libc::POLLIN | libc::POLLHUP | libc::POLLERR)) != 0 {
            let mut chunk = [0u8; 65536];
            match stream.read(&mut chunk) {
                Ok(0) => {
                    self.stream = None;
                    return events;
                }
                Ok(n) => self.rx.extend_from_slice(&chunk[..n]),
                Err(e) if e.kind() == std::io::ErrorKind::WouldBlock => {}
                Err(e) => {
                    self.last_error = format!("Wayland read failed: {e}");
                    self.stream = None;
                    return events;
                }
            }
        } else if poll_rc < 0 {
            let err = std::io::Error::last_os_error();
            if err.kind() != std::io::ErrorKind::Interrupted {
                self.last_error = format!("Wayland poll failed: {err}");
                self.stream = None;
                return events;
            }
        }

        while self.rx.len() >= 8 {
            let Some(obj_id) = read_u32(&self.rx, 0) else {
                break;
            };
            let Some(size_op) = read_u32(&self.rx, 4) else {
                break;
            };
            let size = (size_op >> 16) as usize;
            let opcode = (size_op & 0xFFFF) as u16;
            if size < 8 || self.rx.len() < size {
                break;
            }
            let body = self.rx[8..size].to_vec();
            self.rx.drain(..size);
            self.handle_core_event(obj_id, opcode, &body);
            events.push(WaylandEvent {
                obj_id,
                opcode,
                body,
            });
        }

        self.reap_overflow_slots();
        events
    }

    fn handle_core_event(&mut self, obj_id: u32, opcode: u16, body: &[u8]) {
        if obj_id == WL_DISPLAY_ID && opcode == 0 && body.len() >= 12 {
            let err_obj = read_u32(body, 0).unwrap_or(0);
            let code = read_u32(body, 4).unwrap_or(0);
            let msg = unpack_string(body, 8).map(|(s, _)| s).unwrap_or_default();
            self.last_error = format!("Wayland error on obj {err_obj} (code {code}): {msg}");
        } else if obj_id == self.layer_surface_id && opcode == 0 && body.len() >= 12 {
            if let Some(serial) = read_u32(body, 0) {
                let _ = self.send(self.layer_surface_id, 6, &serial.to_ne_bytes()); // ack_configure
                self.configured = true;
            }
        } else if obj_id == self.layer_surface_id && opcode == 1 {
            // Layer surface closed by compositor.
            self.configured = false;
        } else if opcode == 0 {
            for slot in self.slots.iter_mut().chain(self.overflow_slots.iter_mut()) {
                if slot.buffer_id == obj_id {
                    slot.busy = false;
                    return;
                }
            }
            if let Some(out) = self.outputs.iter_mut().find(|o| o.obj_id == obj_id) {
                if body.len() >= 20 {
                    if let (Some(x), Some(y)) = (read_i32(body, 0), read_i32(body, 4)) {
                        out.x = x;
                        out.y = y;
                    }
                }
            }
        } else if let Some(out) = self.outputs.iter_mut().find(|o| o.obj_id == obj_id) {
            if opcode == 1 && body.len() >= 16 {
                if let (Some(flags), Some(w), Some(h)) =
                    (read_u32(body, 0), read_i32(body, 4), read_i32(body, 8))
                {
                    if (flags & 1) != 0 {
                        out.width = w;
                        out.height = h;
                    }
                }
            } else if opcode == 3 && body.len() >= 4 {
                if let Some(scale) = read_i32(body, 0) {
                    out.scale = scale.max(1);
                }
            }
        }
    }

    fn reap_overflow_slots(&mut self) {
        let mut to_destroy = Vec::new();
        self.overflow_slots.retain(|slot| {
            if slot.busy {
                true
            } else {
                to_destroy.push(slot.buffer_id);
                false
            }
        });
        for bid in to_destroy {
            let _ = self.send(bid, 0, &[]); // wl_buffer.destroy
        }
    }

    fn roundtrip(&mut self, timeout_ms: i32) -> bool {
        if self.stream.is_none() {
            return false;
        }
        let cb_id = self.alloc_id();
        if self.send(WL_DISPLAY_ID, 0, &cb_id.to_ne_bytes()).is_err() {
            return false;
        }
        let mut remaining = timeout_ms;
        while self.stream.is_some() && remaining > 0 {
            let step = remaining.min(50);
            let events = self.pump(step);
            remaining -= step;
            if events.iter().any(|ev| ev.obj_id == cb_id && ev.opcode == 0) {
                return true;
            }
        }
        false
    }

    fn create_shm_slot(&mut self, width: u32, height: u32) -> Result<ShmSlot, String> {
        let stride = (width as usize)
            .checked_mul(4)
            .ok_or("Wayland SHM stride overflow")?;
        let size = stride
            .checked_mul(height as usize)
            .ok_or("Wayland SHM buffer size overflow")?;
        if size == 0 || size > i32::MAX as usize {
            return Err("invalid Wayland SHM buffer size".to_owned());
        }

        // Safety: static NUL-terminated name; MFD_CLOEXEC avoids leaking fd across exec.
        let fd = unsafe { libc::memfd_create(b"fishao-hud\0".as_ptr() as *const libc::c_char, libc::MFD_CLOEXEC) };
        if fd < 0 {
            return Err(format!("memfd_create failed: {}", std::io::Error::last_os_error()));
        }

        let init_res = (|| -> Result<(MmapBuf, u32), String> {
            // Safety: `fd` is a valid newly created memfd owned by this scope.
            if unsafe { libc::ftruncate(fd, size as libc::off_t) } != 0 {
                return Err(format!("ftruncate failed: {}", std::io::Error::last_os_error()));
            }
            // Safety: maps the full `size` bytes of `fd` as private-to-client + shared with compositor.
            let raw = unsafe {
                libc::mmap(
                    ptr::null_mut(),
                    size,
                    libc::PROT_READ | libc::PROT_WRITE,
                    libc::MAP_SHARED,
                    fd,
                    0,
                )
            };
            if raw == libc::MAP_FAILED || raw.is_null() {
                return Err(format!("mmap failed: {}", std::io::Error::last_os_error()));
            }
            let mmap = MmapBuf {
                ptr: raw as *mut u8,
                len: size,
            };

            let pool_id = self.alloc_id();
            let mut pool_body = Vec::with_capacity(8);
            push_u32(&mut pool_body, pool_id);
            push_i32(&mut pool_body, size as i32);
            self.send_with_fd(self.shm_id, 0, &pool_body, fd)?; // wl_shm.create_pool

            let buf_id = self.alloc_id();
            let mut buf_body = Vec::with_capacity(24);
            push_u32(&mut buf_body, buf_id);
            push_i32(&mut buf_body, 0); // offset
            push_i32(&mut buf_body, width as i32);
            push_i32(&mut buf_body, height as i32);
            push_i32(&mut buf_body, stride as i32);
            push_u32(&mut buf_body, SHM_FORMAT_ARGB8888);
            self.send(pool_id, 0, &buf_body)?; // wl_shm_pool.create_buffer
            self.send(pool_id, 1, &[])?; // wl_shm_pool.destroy (wl_buffer keeps backing alive)
            Ok((mmap, buf_id))
        })();

        // Safety: always close our local fd copy; mmap and wl_buffer retain references.
        unsafe {
            libc::close(fd);
        }

        let (mmap, buffer_id) = init_res?;
        Ok(ShmSlot {
            mmap,
            width,
            height,
            buffer_id,
            busy: false,
        })
    }

    fn ensure_slot_ring_size(&mut self, width: u32, height: u32) -> Result<(), String> {
        let same_size = !self.slots.is_empty()
            && self
                .slots
                .iter()
                .all(|s| s.width == width && s.height == height);
        if same_size {
            return Ok(());
        }

        // Move old slots into overflow so busy mappings are only unmapped after release.
        let old = mem::take(&mut self.slots);
        self.overflow_slots.extend(old);
        self.reap_overflow_slots();

        let slot0 = self.create_shm_slot(width, height)?;
        let slot1 = self.create_shm_slot(width, height)?;
        self.slots.push(slot0);
        self.slots.push(slot1);
        Ok(())
    }

    fn commit_pixels(&mut self, pixels: Option<&[u8]>, width: u32, height: u32) -> Result<(), String> {
        self.ensure_slot_ring_size(width, height)?;
        let expected_len = (width as usize) * (height as usize) * 4;

        let mut busy_flags: Vec<bool> = self.slots.iter().map(|s| s.busy).collect();
        let mut slot_idx = select_free_slot(&busy_flags);
        if slot_idx.is_none() {
            for _ in 0..RELEASE_WAIT_ATTEMPTS {
                self.pump(RELEASE_WAIT_STEP_MS);
                if self.stream.is_none() {
                    return Err("Wayland compositor disconnected".to_owned());
                }
                busy_flags = self.slots.iter().map(|s| s.busy).collect();
                slot_idx = select_free_slot(&busy_flags);
                if slot_idx.is_some() {
                    break;
                }
            }
        }

        let (buf_id, use_overflow) = if let Some(idx) = slot_idx {
            let slot = &mut self.slots[idx];
            let dst = slot.mmap.as_mut_slice();
            match pixels {
                Some(src) => dst[..expected_len].copy_from_slice(&src[..expected_len]),
                None => dst[..expected_len].fill(0),
            }
            slot.busy = true;
            (slot.buffer_id, false)
        } else {
            // Fallback when both ring slots are still held by the compositor.
            let mut overflow_slot = self.create_shm_slot(width, height)?;
            let dst = overflow_slot.mmap.as_mut_slice();
            match pixels {
                Some(src) => dst[..expected_len].copy_from_slice(&src[..expected_len]),
                None => dst[..expected_len].fill(0),
            }
            overflow_slot.busy = true;
            let bid = overflow_slot.buffer_id;
            self.overflow_slots.push(overflow_slot);
            (bid, true)
        };

        let mut attach_body = Vec::with_capacity(12);
        push_u32(&mut attach_body, buf_id);
        push_i32(&mut attach_body, 0);
        push_i32(&mut attach_body, 0);
        self.send(self.surface_id, 1, &attach_body)?; // wl_surface.attach

        let mut dmg_body = Vec::with_capacity(16);
        push_i32(&mut dmg_body, 0);
        push_i32(&mut dmg_body, 0);
        if self.compositor_version >= 4 {
            push_i32(&mut dmg_body, width as i32);
            push_i32(&mut dmg_body, height as i32);
            self.send(self.surface_id, 9, &dmg_body)?; // wl_surface.damage_buffer
        } else {
            let s = self.last_buffer_scale.max(1) as u32;
            push_i32(&mut dmg_body, width.div_ceil(s) as i32);
            push_i32(&mut dmg_body, height.div_ceil(s) as i32);
            self.send(self.surface_id, 2, &dmg_body)?; // wl_surface.damage
        }

        self.send(self.surface_id, 6, &[])?; // wl_surface.commit
        self.pump(0);

        if !use_overflow {
            self.reap_overflow_slots();
        }

        if self.stream.is_none() {
            return Err("Wayland compositor disconnected".to_owned());
        }
        if !self.last_error.is_empty() {
            return Err(self.last_error.clone());
        }
        Ok(())
    }

    fn destroy_surface(&mut self) {
        self.hidden = false;
        self.configured = false;
        self.bound_output_id = 0;
        self.last_geom = None;
        self.last_buffer_scale = 1;

        if self.stream.is_some() {
            if self.layer_surface_id != 0 {
                let _ = self.send(self.layer_surface_id, 7, &[]); // zwlr_layer_surface_v1.destroy
            }
            if self.surface_id != 0 {
                let _ = self.send(self.surface_id, 0, &[]); // wl_surface.destroy
            }
            let buf_ids: Vec<u32> = self
                .slots
                .iter()
                .chain(self.overflow_slots.iter())
                .map(|s| s.buffer_id)
                .collect();
            for bid in buf_ids {
                let _ = self.send(bid, 0, &[]); // wl_buffer.destroy
            }
        }

        self.layer_surface_id = 0;
        self.surface_id = 0;
        self.slots.clear();
        self.overflow_slots.clear();
    }
}

fn resolve_wayland_socket_path() -> Result<PathBuf, String> {
    let display = env::var("WAYLAND_DISPLAY").unwrap_or_default();
    if display.is_empty() {
        return Err("WAYLAND_DISPLAY is not set".to_owned());
    }
    let path = if display.starts_with('/') {
        PathBuf::from(display)
    } else {
        let runtime_dir = env::var("XDG_RUNTIME_DIR").unwrap_or_default();
        if runtime_dir.is_empty() {
            return Err("XDG_RUNTIME_DIR is not set".to_owned());
        }
        PathBuf::from(runtime_dir).join(display)
    };
    if !path.exists() {
        return Err(format!("Wayland socket does not exist: {}", path.display()));
    }
    Ok(path)
}

impl OverlayBackend for WaylandOverlayBackend {
    fn name(&self) -> &'static str {
        "wayland-layer-shell"
    }

    fn present(&mut self, placement: OverlayPlacement, canvas: &OverlayCanvas) -> Result<(), String> {
        let expected_len = (canvas.width as usize)
            .checked_mul(canvas.height as usize)
            .and_then(|px| px.checked_mul(4))
            .ok_or("overlay canvas size overflow")?;
        if canvas.width == 0 || canvas.height == 0 || canvas.data.len() < expected_len {
            return Err("invalid or empty overlay canvas".to_owned());
        }

        if self.stream.is_none() {
            *self = Self::connect()?;
        }
        self.pump(0);
        if self.stream.is_none() {
            return Err("Wayland compositor disconnected".to_owned());
        }

        let (output_id, out_x, out_y, out_scale) =
            pick_output(&self.outputs, placement.monitor_x, placement.monitor_y);
        let dpr = if placement.dpr.is_finite() && placement.dpr >= 1.0 {
            placement.dpr
        } else {
            1.0
        };
        let rounded_dpr = dpr.round();
        let use_buffer_scale = self.compositor_version >= 3
            && out_scale >= 2
            && (dpr - rounded_dpr).abs() < 0.01
            && (rounded_dpr as i32) == out_scale
            && canvas.width % (out_scale as u32) == 0
            && canvas.height % (out_scale as u32) == 0;
        // Keep margin and surface dimensions in the same coordinate space: only
        // divide by `out_scale` when `set_buffer_scale(out_scale)` is active.
        let (buffer_scale, logical_w, logical_h, eff_dpr) = if use_buffer_scale {
            let s = out_scale as u32;
            (out_scale, canvas.width / s, canvas.height / s, out_scale as f32)
        } else {
            (1, canvas.width, canvas.height, 1.0)
        };
        let margin_left = (((placement.x - out_x) as f32) / eff_dpr).round().max(0.0) as i32;
        let margin_top = (((placement.y - out_y) as f32) / eff_dpr).round().max(0.0) as i32;
        let geom = (margin_left, margin_top, logical_w, logical_h, buffer_scale);

        if self.surface_id == 0 || !self.configured || output_id != self.bound_output_id {
            self.destroy_surface();

            self.surface_id = self.alloc_id();
            self.send(self.compositor_id, 0, &self.surface_id.to_ne_bytes())?; // create_surface

            // Empty input region => 100% click-through.
            let region_id = self.alloc_id();
            self.send(self.compositor_id, 1, &region_id.to_ne_bytes())?; // create_region
            self.send(self.surface_id, 5, &region_id.to_ne_bytes())?; // set_input_region
            self.send(region_id, 0, &[])?; // wl_region.destroy

            if self.compositor_version >= 3 && buffer_scale != 1 {
                self.send(self.surface_id, 8, &buffer_scale.to_ne_bytes())?; // set_buffer_scale
            }
            self.last_buffer_scale = buffer_scale;

            self.layer_surface_id = self.alloc_id();
            let mut ls_body = Vec::with_capacity(48);
            push_u32(&mut ls_body, self.layer_surface_id);
            push_u32(&mut ls_body, self.surface_id);
            push_u32(&mut ls_body, output_id);
            push_u32(&mut ls_body, LAYER_OVERLAY);
            ls_body.extend_from_slice(&pack_string(Some("fishao-market-hud")));
            self.send(self.layer_shell_id, 0, &ls_body)?; // get_layer_surface
            self.bound_output_id = output_id;

            self.send(
                self.layer_surface_id,
                1,
                &(ANCHOR_TOP | ANCHOR_LEFT).to_ne_bytes(),
            )?; // set_anchor
            self.send(self.layer_surface_id, 2, &(-1i32).to_ne_bytes())?; // exclusive_zone = -1
            self.send(self.layer_surface_id, 4, &KEYBOARD_NONE.to_ne_bytes())?; // keyboard_interactivity

            let mut size_body = Vec::with_capacity(8);
            push_u32(&mut size_body, logical_w);
            push_u32(&mut size_body, logical_h);
            self.send(self.layer_surface_id, 0, &size_body)?; // set_size

            let mut margin_body = Vec::with_capacity(16);
            push_i32(&mut margin_body, margin_top);
            push_i32(&mut margin_body, 0);
            push_i32(&mut margin_body, 0);
            push_i32(&mut margin_body, margin_left);
            self.send(self.layer_surface_id, 3, &margin_body)?; // set_margin

            self.send(self.surface_id, 6, &[])?; // initial commit without buffer
            self.last_geom = Some(geom);

            for _ in 0..CONFIGURE_ATTEMPTS {
                self.pump(CONFIGURE_STEP_MS);
                if self.configured || self.stream.is_none() {
                    break;
                }
            }
            if !self.configured {
                return Err("Wayland compositor did not configure layer surface".to_owned());
            }
            self.hidden = false;
        } else if self.last_geom != Some(geom) {
            let size_or_scale_changed = self
                .last_geom
                .map_or(true, |(_, _, pw, ph, ps)| pw != logical_w || ph != logical_h || ps != buffer_scale);
            if self.compositor_version >= 3 && buffer_scale != self.last_buffer_scale {
                self.send(self.surface_id, 8, &buffer_scale.to_ne_bytes())?; // set_buffer_scale
                self.last_buffer_scale = buffer_scale;
            }
            let mut size_body = Vec::with_capacity(8);
            push_u32(&mut size_body, logical_w);
            push_u32(&mut size_body, logical_h);
            self.send(self.layer_surface_id, 0, &size_body)?; // set_size

            let mut margin_body = Vec::with_capacity(16);
            push_i32(&mut margin_body, margin_top);
            push_i32(&mut margin_body, 0);
            push_i32(&mut margin_body, 0);
            push_i32(&mut margin_body, margin_left);
            self.send(self.layer_surface_id, 3, &margin_body)?; // set_margin
            self.last_geom = Some(geom);

            if size_or_scale_changed {
                // Request a fresh configure from strict wlroots compositors before attaching a resized buffer.
                self.configured = false;
                self.send(self.surface_id, 6, &[])?; // wl_surface.commit
                for _ in 0..5 {
                    self.pump(CONFIGURE_STEP_MS);
                    if self.configured || self.stream.is_none() {
                        break;
                    }
                }
                self.configured = true;
            }
        }

        self.commit_pixels(Some(&canvas.data[..expected_len]), canvas.width, canvas.height)?;
        self.hidden = false;
        Ok(())
    }

    fn hide(&mut self) -> Result<(), String> {
        // Keep the layer surface alive and commit an all-zero transparent buffer so
        // compositors such as KWin never run Scale/Fade map/unmap animations.
        if self.stream.is_some() && self.surface_id != 0 && self.configured {
            if !self.hidden {
                if let Some(first) = self.slots.first() {
                    let (w, h) = (first.width, first.height);
                    if w > 0 && h > 0 {
                        self.commit_pixels(None, w, h)?;
                    }
                } else {
                    self.pump(0);
                }
                self.hidden = true;
            } else {
                self.pump(0);
            }
        }
        Ok(())
    }

    fn close(&mut self) {
        self.destroy_surface();
        self.stream = None;
        self.rx.clear();
        self.globals.clear();
        self.outputs.clear();
    }
}

impl Drop for WaylandOverlayBackend {
    fn drop(&mut self) {
        self.close();
    }
}
