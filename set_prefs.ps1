$ErrorActionPreference='Continue'
$prn = "MPT-III Thermal"
$formName = "MPT80mm"

Write-Output "=================================================================="
Write-Output "  WRITE PRINTER DEFAULTS VIA DEVMODE"
Write-Output "=================================================================="

Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;

public static class DevModeSet {
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    public struct DEVMODE {
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] public string dmDeviceName;
        public ushort dmSpecVersion;
        public ushort dmDriverVersion;
        public ushort dmSize;
        public ushort dmDriverExtra;
        public uint   dmFields;
        public short  dmOrientation;
        public short  dmPaperSize;
        public short  dmPaperLength;
        public short  dmPaperWidth;
        public short  dmScale;
        public short  dmCopies;
        public short  dmDefaultSource;
        public short  dmPrintQuality;
        public short  dmColor;
        public short  dmDuplex;
        public short  dmYResolution;
        public short  dmTTOption;
        public short  dmCollate;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] public string dmFormName;
        public ushort dmLogPixels;
        public uint   dmBitsPerPel;
        public uint   dmPelsWidth;
        public uint   dmPelsHeight;
        public uint   dmDisplayFlags;
        public uint   dmDisplayFrequency;
        public uint   dmICMMethod;
        public uint   dmICMIntent;
        public uint   dmMediaType;
        public uint   dmDitherType;
        public uint   dmReserved1;
        public uint   dmReserved2;
        public uint   dmPanningWidth;
        public uint   dmPanningHeight;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct PRINTER_INFO_9 {
        public IntPtr pDevMode;
        public IntPtr pSecurityDescriptor;
    }

    const int DM_ORIENTATION = 0x00000001;
    const int DM_PAPERSIZE   = 0x00000002;
    const int DM_COPIES      = 0x00000100;
    const int DM_FORMNAME    = 0x00010000;
    const int DM_OUT_BUFFER  = 0x00000002;
    const int DM_IN_BUFFER   = 0x00000008;

    [DllImport("winspool.drv", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool OpenPrinter(string pPrinterName, out IntPtr phPrinter, IntPtr pDefault);

    [DllImport("winspool.drv", SetLastError = true)]
    static extern bool ClosePrinter(IntPtr hPrinter);

    [DllImport("winspool.drv", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern int DocumentProperties(IntPtr hWnd, IntPtr hPrinter, string pDeviceName,
        IntPtr pDevModeOutput, IntPtr pDevModeInput, int fMode);

    [DllImport("winspool.drv", SetLastError = true)]
    static extern bool SetPrinter(IntPtr hPrinter, uint Level, IntPtr pPrinter, uint Command);

    public static string Apply(string printer, short orientation, short paperSize,
                               string formName, short copies) {
        IntPtr h;
        if (!OpenPrinter(printer, out h, IntPtr.Zero))
            return "OpenPrinter failed: " + Marshal.GetLastWin32Error();
        IntPtr buf = IntPtr.Zero;
        IntPtr pi9 = IntPtr.Zero;
        try {
            DEVMODE probe = new DEVMODE();
            probe.dmDeviceName = printer;
            probe.dmSize = (ushort)Marshal.SizeOf(typeof(DEVMODE));
            probe.dmDriverExtra = 0;

            IntPtr probePtr = Marshal.AllocHGlobal(Marshal.SizeOf(typeof(DEVMODE)));
            Marshal.StructureToPtr(probe, probePtr, false);
            int need = DocumentProperties(IntPtr.Zero, h, printer, probePtr, IntPtr.Zero, 0);
            Marshal.FreeHGlobal(probePtr);
            if (need <= 0) return "DocumentProperties(size) returned " + need;
            if (need < 220) need = 4096;

            buf = Marshal.AllocHGlobal(need);
            for (int i = 0; i < need; i++) Marshal.WriteByte(buf, i, 0);

            int r = DocumentProperties(IntPtr.Zero, h, printer, buf, IntPtr.Zero, DM_OUT_BUFFER);
            if (r < 0) return "DocumentProperties(out) returned " + r;

            DEVMODE dm = (DEVMODE)Marshal.PtrToStructure(buf, typeof(DEVMODE));
            dm.dmFields |= DM_ORIENTATION | DM_PAPERSIZE | DM_COPIES;
            dm.dmOrientation = orientation;          // 1 = portrait, 2 = landscape
            dm.dmPaperSize = paperSize;              // 256 = DMPAPER_USER (custom form)
            dm.dmCopies = copies;
            if (formName != null && formName.Length > 0) {
                dm.dmFields |= DM_FORMNAME;
                dm.dmFormName = formName;
            }
            Marshal.StructureToPtr(dm, buf, false);

            r = DocumentProperties(IntPtr.Zero, h, printer, buf, buf,
                                   DM_IN_BUFFER | DM_OUT_BUFFER);
            if (r < 0) return "DocumentProperties(in/out) returned " + r;

            PRINTER_INFO_9 info = new PRINTER_INFO_9();
            info.pDevMode = buf;
            info.pSecurityDescriptor = IntPtr.Zero;
            pi9 = Marshal.AllocHGlobal(Marshal.SizeOf(typeof(PRINTER_INFO_9)));
            Marshal.StructureToPtr(info, pi9, false);

            if (!SetPrinter(h, 9, pi9, 0))
                return "SetPrinter failed: " + Marshal.GetLastWin32Error();
            return "OK";
        } finally {
            if (pi9 != IntPtr.Zero) Marshal.FreeHGlobal(pi9);
            if (buf != IntPtr.Zero) Marshal.FreeHGlobal(buf);
            ClosePrinter(h);
        }
    }
}
'@ -ErrorAction Stop

Write-Output "[1] DEVMODE helper compiled"

Write-Output "[2] applying: Orientation=Portrait, PaperSize=custom(256), Form=$formName, Copies=1"
$r = [DevModeSet]::Apply($prn, [int16]1, [int16]256, $formName, [int16]1)
Write-Output ("    result: " + $r)

Write-Output ""
Write-Output "[3] verify:"
Get-PrintConfiguration -PrinterName $prn -ErrorAction SilentlyContinue |
  Select-Object PrinterName, PaperSize, Orientation, Color, Duplexing, Collate |
  Format-List | Out-String -Width 120 | Write-Output

Write-Output "[4] available custom forms on this printer:"
$forms = Get-PrinterProperty -PrinterName $prn -ErrorAction SilentlyContinue
Write-Output "    (form list is stored per-driver; check dialog UI)"

Write-Output ""
Write-Output "=================================================================="
Write-Output "  DONE"
Write-Output "=================================================================="
