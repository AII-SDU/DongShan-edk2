/** @file
  Serial timing records for the standalone SRA1-20 diagnostic build.
  SPDX-License-Identifier: BSD-2-Clause-Patent
**/

#ifndef SRA1_BOOT_PROFILE_H_
#define SRA1_BOOT_PROFILE_H_

#include <Library/BaseLib.h>
#include <Library/SerialPortLib.h>

typedef struct {
  CONST CHAR8  *Key;
  UINT64       Value;
} SRA1_PERF_FIELD;

STATIC CHAR8 *
Sra1PerfText (CHAR8 *Out, CONST CHAR8 *Text)
{
  while (*Text != '\0') {
    *Out++ = *Text++;
  }

  return Out;
}

STATIC CHAR8 *
Sra1PerfHex (CHAR8 *Out, UINT64 Value)
{
  INTN         Shift;
  CONST CHAR8  *Digits = "0123456789abcdef";

  Shift = 60;
  while ((Shift > 0) && (Value >> Shift == 0)) {
    Shift -= 4;
  }

  for (; Shift >= 0; Shift -= 4) {
    *Out++ = Digits[(Value >> Shift) & 0xf];
  }

  return Out;
}

STATIC VOID
Sra1PerfWrite (
  CONST CHAR8            *Stage,
  UINT64                 Begin,
  UINT64                 End,
  CONST SRA1_PERF_FIELD  *Fields,
  UINTN                  FieldCount
  )
{
  STATIC BOOLEAN  SerialReady;
  CHAR8           Line[256];
  CHAR8           *Out;
  UINTN           Index;
  UINTN           Length;
  UINTN           Written;

  // Each instrumented image has its own SBI serial library state.
  if (!SerialReady) {
    SerialPortInitialize ();
    SerialReady = TRUE;
  }

  Out = Sra1PerfText (Line, "\r\nSRA1PERF v1 ");
  Out = Sra1PerfText (Out, Stage);
  *Out++ = ' ';
  Out = Sra1PerfHex (Out, Begin);
  *Out++ = ' ';
  Out = Sra1PerfHex (Out, End);
  for (Index = 0; Index < FieldCount; ++Index) {
    *Out++ = ' ';
    Out = Sra1PerfText (Out, Fields[Index].Key);
    *Out++ = '=';
    Out = Sra1PerfHex (Out, Fields[Index].Value);
  }

  *Out++ = '\r';
  *Out++ = '\n';
  Length = (UINTN)(Out - Line);
  Out = Line;
  while (Length != 0) {
    Written = SerialPortWrite ((UINT8 *)Out, Length);
    if (Written == 0 || Written > Length) {
      break;
    }

    Length -= Written;
    Out += Written;
  }
}

#define SRA1_NOW()  RiscVReadTimer ()
#define SRA1_SPAN(Stage, Begin, End)  Sra1PerfWrite (Stage, Begin, End, NULL, 0)
#define SRA1_FIELDS(Stage, Begin, End, ...) \
  do { \
    CONST SRA1_PERF_FIELD Fields[] = { __VA_ARGS__ }; \
    Sra1PerfWrite (Stage, Begin, End, Fields, ARRAY_SIZE (Fields)); \
  } while (0)

#endif
